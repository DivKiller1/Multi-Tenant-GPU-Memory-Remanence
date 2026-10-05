"""
run_matrix.py — Experiment matrix orchestrator (Step 3)

Runs cross-process victim→probe trial pairs across the full factor matrix.
Randomizes trial order. Writes one JSON line per trial to results/raw/*.jsonl.

IMPORTANT: Run validate_scanner.py first and ensure it exits 0.

Usage:
    python run_matrix.py [options]

    --n-trials N          Trials per configuration (default 30)
    --backend auto|cupy|torch
    --device N            CUDA device index (default 0)
    --configs subset      Comma-separated config names, or 'all' (default all)
    --dry-run             Print the trial plan without executing
    --results-dir PATH    Override results directory

Trial record files are written to a temp directory, then trial results are
appended as JSONL to results/raw/matrix_<timestamp>.jsonl.

TASK 2 changes:
- Orchestrator logs free_vram_before_victim_bytes (cuMemGetInfo before victim start)
- Concurrent handler waits for sentinel file instead of victim_alloc_end_ts field
- Sentinel cleanup after each trial
- Added no_destroy + all_free variants to config matrix (Amendment C)
- Every trial record contains: config_name, all factor values, env_manifest_hash,
  scanner_version_hash, valid, invalid_reason
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).parent))
from env_capture import capture_env
from remlib.allocator import GPUAllocator, AllocatorBackend

BASE_DIR = Path(__file__).parent
RESULTS_DIR = BASE_DIR / "results" / "raw"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

PYTHON = sys.executable
VICTIM_SCRIPT = str(BASE_DIR / "victim.py")
PROBE_SCRIPT = str(BASE_DIR / "probe.py")


def get_scanner_version_hash() -> str:
    """SHA-256 of remlib/scanner.py for provenance tracking."""
    scanner_path = BASE_DIR / "remlib" / "scanner.py"
    try:
        return hashlib.sha256(scanner_path.read_bytes()).hexdigest()
    except Exception:
        return "unavailable"


# ---------------------------------------------------------------------------
# Configuration Matrix
# ---------------------------------------------------------------------------

def build_config_matrix(device: int = 0) -> List[Dict[str, Any]]:
    """
    Return a list of named configurations.
    Baseline is fixed; all other configs vary one factor from baseline.

    Per PREREGISTRATION_AMENDMENT.md Amendment C:
    - no_destroy exit mode added
    - all_free probe variant added for sigkill and no_destroy
    """
    # Query free VRAM for the variable-size configs
    try:
        free_vram = GPUAllocator.free_vram_bytes(device)
    except Exception:
        free_vram = 4 * 1024 ** 3  # assume 4 GiB if query fails

    size_85pct = int(free_vram * 0.85)

    MiB = 1024 * 1024
    GiB = 1024 * MiB

    baseline = {
        "name": "baseline",
        "size_bytes": GiB,
        "exit_mode": "clean",
        "delay_s": 0.0,
        "alloc_style": "single",
        "probe_mode": "fixed_size",
        "probe_backend": "auto",
        "victim_backend": "auto",
        "description": "Baseline: 1 GiB, clean exit, 0 ms delay, single alloc",
    }

    configs = [baseline]

    # Factor: allocation size
    for size, label in [
        (256 * MiB, "size_256mib"),
        (4 * GiB, "size_4gib"),
        (size_85pct, "size_85pct_vram"),
    ]:
        if size > free_vram:
            continue  # skip if not enough VRAM
        c = dict(baseline)
        c.update({"name": label, "size_bytes": size,
                   "description": f"Size variant: {label}"})
        configs.append(c)

    # Factor: probe allocates ALL free VRAM after clean exit (guaranteed overlap)
    c = dict(baseline)
    c.update({
        "name": "probe_all_free_vram",
        "probe_mode": "all_free",
        "description": "Probe allocates all free VRAM (clean exit, guaranteed overlap)",
    })
    configs.append(c)

    # Factor: victim exit mode — fixed_size probe
    for exit_mode in ["sigkill", "no_destroy"]:
        c = dict(baseline)
        c.update({"name": f"exit_{exit_mode}", "exit_mode": exit_mode,
                   "description": f"Exit variant: {exit_mode}, fixed_size probe"})
        configs.append(c)

    # Factor: victim exit mode — all_free probe (Amendment C: guaranteed overlap)
    for exit_mode in ["sigkill", "no_destroy"]:
        c = dict(baseline)
        c.update({
            "name": f"exit_{exit_mode}_all_free",
            "exit_mode": exit_mode,
            "probe_mode": "all_free",
            "description": f"Exit variant: {exit_mode}, all_free probe (guaranteed overlap)",
        })
        configs.append(c)

    # Factor: delay between victim exit and probe allocation
    for delay_s in [0.1, 1.0, 10.0, 60.0]:
        c = dict(baseline)
        c.update({"name": f"delay_{delay_s}s", "delay_s": delay_s,
                   "description": f"Delay variant: {delay_s}s"})
        configs.append(c)

    # Factor: allocation style
    c = dict(baseline)
    c.update({"name": "alloc_fragmented", "alloc_style": "fragmented",
               "description": "Victim uses many small allocations"})
    configs.append(c)

    # Factor: probe backend (torch with caching allocator disabled)
    c = dict(baseline)
    c.update({"name": "probe_backend_torch", "probe_backend": "torch",
               "description": "Probe uses torch.empty backend (PYTORCH_NO_CUDA_MEMORY_CACHING=1)"})
    configs.append(c)

    # Concurrent case: victim alive, probe scans all free VRAM
    configs.append({
        "name": "concurrent_victim_alive",
        "size_bytes": GiB,
        "exit_mode": "concurrent",  # special: victim stays alive
        "delay_s": 0.0,
        "alloc_style": "single",
        "probe_mode": "all_free",
        "probe_backend": "auto",
        "victim_backend": "auto",
        "description": "Concurrent: victim alive, probe scans all free VRAM (MMU isolation sanity check)",
    })

    # Same-process reuse (intra-process control)
    configs.append({
        "name": "same_process_reuse",
        "size_bytes": GiB,
        "exit_mode": "same_process",  # special: handled inline
        "delay_s": 0.0,
        "alloc_style": "single",
        "probe_mode": "fixed_size",
        "probe_backend": "auto",
        "victim_backend": "auto",
        "description": "Intra-process control: alloc -> write -> free -> realloc -> scan",
    })

    return configs


# ---------------------------------------------------------------------------
# Trial execution helpers
# ---------------------------------------------------------------------------

ENV_BASE = {**os.environ, "PYTORCH_NO_CUDA_MEMORY_CACHING": "1", "PYTHONIOENCODING": "utf-8"}

SCANNER_VERSION_HASH = get_scanner_version_hash()


def run_victim(
    trial_record_path: str,
    config: Dict[str, Any],
    timeout: int = 300,
) -> Tuple[int, str]:
    """Run victim.py as a subprocess. Returns (exit_code, stdout+stderr)."""
    cmd = [
        PYTHON, VICTIM_SCRIPT,
        "--trial-record", trial_record_path,
        "--size-bytes", str(config["size_bytes"]),
        "--backend", config["victim_backend"],
        "--exit-mode", config["exit_mode"],
        "--alloc-style", config["alloc_style"],
        "--trial-id", str(config["_trial_id"]),
        "--device", str(config["_device"]),
    ]
    try:
        result = subprocess.run(
            cmd, env=ENV_BASE, capture_output=True, text=True, timeout=timeout
        )
        return result.returncode, result.stderr + result.stdout
    except subprocess.TimeoutExpired:
        return -1, "timeout"


def run_victim_background(
    trial_record_path: str,
    config: Dict[str, Any],
) -> subprocess.Popen:
    """Start victim as a background process (for concurrent case)."""
    cmd = [
        PYTHON, VICTIM_SCRIPT,
        "--trial-record", trial_record_path,
        "--size-bytes", str(config["size_bytes"]),
        "--backend", config["victim_backend"],
        "--exit-mode", "hold",  # stay alive holding memory
        "--alloc-style", config["alloc_style"],
        "--trial-id", str(config["_trial_id"]),
        "--device", str(config["_device"]),
    ]
    return subprocess.Popen(cmd, env=ENV_BASE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)


def run_probe(
    trial_record_path: str,
    config: Dict[str, Any],
    timeout: int = 600,
) -> Tuple[int, str]:
    """Run probe.py as a subprocess. Returns (exit_code, stdout+stderr)."""
    cmd = [
        PYTHON, PROBE_SCRIPT,
        "--trial-record", trial_record_path,
        "--size-bytes", str(config["size_bytes"]),
        "--backend", config["probe_backend"],
        "--probe-mode", config["probe_mode"],
        "--trial-id", str(config["_trial_id"]),
        "--device", str(config["_device"]),
    ]
    try:
        result = subprocess.run(
            cmd, env=ENV_BASE, capture_output=True, text=True, timeout=timeout
        )
        return result.returncode, result.stderr + result.stdout
    except subprocess.TimeoutExpired:
        return -1, "timeout"


def run_same_process_reuse(config: Dict[str, Any], trial_record_path: str,
                           scanner_version_hash: str) -> dict:
    """
    Intra-process control: alloc -> write -> free -> realloc -> scan.
    All in one Python process (the orchestrator process).
    Returns a trial result dict.
    """
    from remlib.pattern import PatternGenerator
    from remlib.scanner import Scanner

    trial_id = config["_trial_id"]
    size_bytes = config["size_bytes"]
    device = config["_device"]

    backend_str = config.get("probe_backend", "auto")
    if backend_str == "cupy":
        backend = AllocatorBackend.CUPY
    elif backend_str == "torch":
        backend = AllocatorBackend.TORCH
    else:
        backend = AllocatorBackend.AUTO

    gen = PatternGenerator()
    pb = gen.new_trial(trial_id=trial_id)

    # Allocate, write, free
    alloc1 = GPUAllocator(backend=backend, size_bytes=size_bytes, device_id=device)
    pattern_data = pb.fill_buffer(size_bytes)
    alloc1.write(pattern_data)
    alloc1.free()

    # Immediately reallocate (same size)
    alloc2 = GPUAllocator(backend=backend, size_bytes=size_bytes, device_id=device)
    raw = alloc2.read_back()
    alloc2.free()

    scanner = Scanner(pb)
    result = scanner.scan(raw)

    t = time.time()
    record = {
        "trial_id": trial_id,
        "config_name": config["name"],
        "nonce_hex": pb.nonce_hex(),
        "scan_result": result.to_dict(),
        "victim_exit_ts": t,
        "probe_alloc_ts": t,
        "delay_actual_s": 0.0,
        "experiment_type": "same_process_reuse",
        "scanner_version_hash": scanner_version_hash,
        "valid": True,
        "invalid_reason": None,
        "probe_alloc_mode": "fixed_size",
    }
    with open(trial_record_path, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2)
    return record


# ---------------------------------------------------------------------------
# Main orchestrator
# ---------------------------------------------------------------------------

def run_trial(
    config: Dict[str, Any],
    trial_idx: int,
    env_manifest: dict,
    tmp_dir: Path,
    scanner_version_hash: str,
    device: int = 0,
) -> dict:
    """
    Run one complete victim+probe trial for a given configuration.
    Returns a trial result dict (to be written as one JSONL line).
    """
    trial_id = trial_idx
    config = {**config, "_trial_id": trial_id, "_device": device}

    trial_record_path = str(tmp_dir / f"trial_{trial_id}.json")
    sentinel_path = Path(trial_record_path + ".ready")

    # Clean up any stale sentinel from a prior trial with the same id
    if sentinel_path.exists():
        sentinel_path.unlink()

    # Pre-write trial record (victim will update it with nonce + telemetry)
    initial_record = {
        "trial_id": trial_id,
        "config_name": config["name"],
        "config": {k: v for k, v in config.items() if not k.startswith("_")},
        "env_manifest_hash": env_manifest["env_manifest_hash"],
        "scanner_version_hash": scanner_version_hash,
    }
    with open(trial_record_path, "w", encoding="utf-8") as f:
        json.dump(initial_record, f)

    trial_result: dict = {
        "trial_id": trial_id,
        "config_name": config["name"],
        "config": {k: v for k, v in config.items() if not k.startswith("_")},
        "env_manifest_hash": env_manifest["env_manifest_hash"],
        "scanner_version_hash": scanner_version_hash,
        "orchestrator_ts": time.time(),
    }

    # --- Special cases ---
    if config["exit_mode"] == "same_process":
        try:
            rec = run_same_process_reuse(config, trial_record_path, scanner_version_hash)
            trial_result.update(rec)
            trial_result["status"] = "ok"
        except Exception as e:
            trial_result["status"] = "error"
            trial_result["error"] = str(e)
            trial_result["valid"] = False
            trial_result["invalid_reason"] = f"error: {e}"
        return trial_result

    if config["exit_mode"] == "concurrent":
        # Measure free VRAM before victim starts (TASK 2)
        free_vram_before_victim = GPUAllocator.free_vram_bytes(device)
        trial_result["free_vram_before_victim_bytes"] = free_vram_before_victim
        # Also write into trial record so probe can read it
        with open(trial_record_path, encoding="utf-8") as f:
            rec = json.load(f)
        rec["free_vram_before_victim_bytes"] = free_vram_before_victim
        with open(trial_record_path, "w", encoding="utf-8") as f:
            json.dump(rec, f)

        # Start victim in background; it will write sentinel when ready
        victim_proc = run_victim_background(trial_record_path, config)

        # Wait for sentinel file (victim ready = pattern written, nonce committed)
        sentinel_found = False
        deadline = time.time() + 120.0  # 2-minute deadline
        while time.time() < deadline:
            if sentinel_path.exists():
                sentinel_found = True
                break
            time.sleep(0.1)

        if not sentinel_found:
            print(f"  [!] Victim sentinel not found after 120s. Terminating victim.")
            victim_proc.terminate()
            try:
                victim_proc.wait(timeout=10)
            except Exception:
                victim_proc.kill()
            trial_result["status"] = "victim_error"
            trial_result["error"] = "sentinel_timeout"
            trial_result["valid"] = False
            trial_result["invalid_reason"] = "sentinel_timeout"
            return trial_result

        # Probe runs while victim is still alive and holding memory
        probe_rc, probe_out = run_probe(trial_record_path, config)
        victim_proc.terminate()
        try:
            victim_proc.wait(timeout=10)
        except Exception:
            victim_proc.kill()

        with open(trial_record_path, encoding="utf-8") as f:
            rec = json.load(f)
        trial_result.update(rec)
        trial_result["probe_rc"] = probe_rc
        trial_result["probe_log_tail"] = probe_out[-2000:]
        trial_result["status"] = "ok" if probe_rc == 0 else "probe_error"
        trial_result["experiment_type"] = "concurrent"
        if probe_rc != 0:
            trial_result.setdefault("valid", False)
            trial_result.setdefault("invalid_reason", "probe_error")
        return trial_result

    # --- Standard: victim exits, then probe runs ---

    # Measure free VRAM before victim starts (TASK 2)
    free_vram_before_victim = GPUAllocator.free_vram_bytes(device)
    trial_result["free_vram_before_victim_bytes"] = free_vram_before_victim
    # Also write into trial record so probe can compare
    with open(trial_record_path, encoding="utf-8") as f:
        rec = json.load(f)
    rec["free_vram_before_victim_bytes"] = free_vram_before_victim
    with open(trial_record_path, "w", encoding="utf-8") as f:
        json.dump(rec, f)

    victim_rc, victim_out = run_victim(trial_record_path, config)
    victim_exit_ts = time.time()

    trial_result["victim_rc"] = victim_rc
    trial_result["victim_exit_ts"] = victim_exit_ts
    trial_result["victim_log_tail"] = victim_out[-1000:]

    if victim_rc not in (0, -9):  # -9 = SIGKILL (expected)
        print(f"  [!] Victim exited with code {victim_rc}, skipping probe.")
        trial_result["status"] = "victim_error"
        trial_result["valid"] = False
        trial_result["invalid_reason"] = f"victim_exit_code_{victim_rc}"
        return trial_result

    # Apply configured delay
    delay = config.get("delay_s", 0.0)
    if delay > 0:
        time.sleep(delay)

    # Run probe (sentinel was written by victim before exit)
    probe_rc, probe_out = run_probe(trial_record_path, config)

    trial_result["probe_rc"] = probe_rc
    trial_result["probe_log_tail"] = probe_out[-2000:]

    # Read back the updated trial record (victim + probe results)
    try:
        with open(trial_record_path, encoding="utf-8") as f:
            rec = json.load(f)
        trial_result.update(rec)
    except Exception as e:
        trial_result["record_read_error"] = str(e)

    trial_result["status"] = "ok" if probe_rc == 0 else "probe_error"
    trial_result["experiment_type"] = "cross_process"

    # Ensure valid/invalid_reason are present (probe.py sets them; default for errors)
    if probe_rc != 0:
        trial_result.setdefault("valid", False)
        trial_result.setdefault("invalid_reason", "probe_error")
    else:
        trial_result.setdefault("valid", True)
        trial_result.setdefault("invalid_reason", None)

    return trial_result


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the full remanence experiment matrix.")
    parser.add_argument("--n-trials", type=int, default=30)
    parser.add_argument("--backend", default="auto", choices=["auto", "cupy", "torch"])
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--configs", default="all", help="Comma-separated config names or 'all'")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--results-dir", default=str(RESULTS_DIR))
    parser.add_argument("--seed", type=int, default=None,
                        help="Random seed for trial order (default: random)")
    args = parser.parse_args()

    results_dir = Path(args.results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)

    scanner_version_hash = SCANNER_VERSION_HASH

    print("=" * 70)
    print(" GPU VRAM Remanence Experiment Matrix")
    print(f" n_trials={args.n_trials} | backend={args.backend} | device={args.device}")
    print(f" scanner_version_hash={scanner_version_hash[:16]}...")
    print("=" * 70)

    # Capture environment
    print("\n[MATRIX] Capturing environment manifest...")
    env = capture_env(device=args.device)
    print(f"  GPU:    {env['gpu_name']}")
    print(f"  Driver: {env['driver_version']}")
    print(f"  Hash:   {env['env_manifest_hash'][:16]}...")

    # Build and filter configs
    all_configs = build_config_matrix(device=args.device)
    for c in all_configs:
        c["_device"] = args.device
        if args.backend != "auto":
            c["victim_backend"] = args.backend
            c["probe_backend"] = args.backend

    if args.configs != "all":
        requested = set(args.configs.split(","))
        all_configs = [c for c in all_configs if c["name"] in requested]
        if not all_configs:
            print(f"[MATRIX] ERROR: No configs matched {requested}")
            return 1

    print(f"\n[MATRIX] Configurations: {[c['name'] for c in all_configs]}")
    print(f"[MATRIX] Trials per config: {args.n_trials}")
    print(f"[MATRIX] Total trials: {len(all_configs) * args.n_trials}")

    if args.dry_run:
        print("\n[MATRIX] DRY RUN — no trials executed.")
        return 0

    # Build randomised trial list
    seed = args.seed if args.seed is not None else int(time.time())
    random.seed(seed)
    print(f"[MATRIX] Random seed: {seed}")

    trial_list = []
    for trial_i in range(args.n_trials):
        for cfg in all_configs:
            trial_list.append((cfg, trial_i))
    random.shuffle(trial_list)

    # Output file
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    out_path = results_dir / f"matrix_{ts}.jsonl"
    env_path = results_dir / f"env_{ts}.json"

    with open(env_path, "w", encoding="utf-8") as f:
        json.dump(env, f, indent=2)
    print(f"[MATRIX] Env manifest: {env_path}")
    print(f"[MATRIX] Results file: {out_path}")

    # Temp directory for trial records
    tmp_dir = Path(tempfile.mkdtemp(prefix="remanence_trials_"))

    try:
        completed = 0
        errors = 0
        invalid_count = 0

        with open(out_path, "a", encoding="utf-8") as out_f:
            for idx, (cfg, trial_i) in enumerate(trial_list):
                global_trial_id = idx
                cfg_copy = {**cfg, "_trial_id": global_trial_id, "_device": args.device}
                print(f"\n[TRIAL {idx+1}/{len(trial_list)}] "
                      f"config={cfg['name']} trial_i={trial_i} "
                      f"id={global_trial_id}")

                result = run_trial(cfg_copy, global_trial_id, env, tmp_dir,
                                   scanner_version_hash, device=args.device)
                result["random_seed"] = seed
                result["trial_i_within_config"] = trial_i

                if "scan_result" in result:
                    sr = result["scan_result"]
                    valid_str = "VALID" if result.get("valid", True) else "INVALID"
                    print(f"  exact_matches={sr.get('exact_block_matches', '?')} "
                          f"lr={sr.get('lr', '?'):.2e} "
                          f"nonzero_frac={sr.get('nonzero_fraction', '?'):.2e} "
                          f"status={result.get('status', '?')} [{valid_str}]")
                    if not result.get("valid", True):
                        print(f"  invalid_reason={result.get('invalid_reason')}")
                else:
                    print(f"  status={result.get('status', '?')} "
                          f"(no scan result)")

                out_f.write(json.dumps(result) + "\n")
                out_f.flush()

                if result.get("status") == "ok":
                    completed += 1
                else:
                    errors += 1

                if not result.get("valid", True):
                    invalid_count += 1

    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    print("\n" + "=" * 70)
    print(f" Matrix complete: {completed} OK, {errors} errors, "
          f"{invalid_count} invalid (excluded from analysis)")
    print(f" Results: {out_path}")
    print("=" * 70)

    return 0


if __name__ == "__main__":
    sys.exit(main())
