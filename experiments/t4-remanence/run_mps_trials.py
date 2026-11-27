"""
run_mps_trials.py — Task 5: Cross-Process Matrix with CUDA MPS Enabled

MPS lets several processes run on one GPU concurrently through a shared server
process. From Volta onwards (the T4 is Turing) each MPS client keeps its own GPU
address space (NVIDIA MPS documentation), so this tests whether memory freed by one
client can be read by a later one when both go through the same MPS server.
(Docstring corrected 2026-11-28, after the run; no code changed. See Amendment 004.)

Configs (n >= 30 each): fixed-size probe, all-free-VRAM probe (guaranteed overlap),
and SIGKILL + all-free probe. Restores the system state on exit.

2026-11-27 revision: probe timeout raised to 900 s (the all-free scan takes ~7 min
on a T4); a trial is valid only if both processes exit 0 AND a scan result exists;
free VRAM is read with nvidia-smi so the orchestrator never becomes an MPS client;
SIGKILL config added; trial order randomised.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).parent
RESULTS_DIR = BASE_DIR / "results" / "raw"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

PYTHON = sys.executable
VICTIM_SCRIPT = str(BASE_DIR / "victim.py")
PROBE_SCRIPT = str(BASE_DIR / "probe.py")

from env_capture import capture_env


def free_vram_bytes_smi(device: int) -> int:
    """Free VRAM via nvidia-smi: no CUDA context, so the orchestrator is not an MPS client."""
    out = subprocess.run(["nvidia-smi", f"--id={device}", "--query-gpu=memory.free",
                          "--format=csv,noheader,nounits"], capture_output=True, text=True)
    try:
        return int(out.stdout.strip().splitlines()[0]) * 1024 * 1024
    except (ValueError, IndexError):
        return -1


def start_mps():
    print("[MPS] Starting nvidia-cuda-mps-control daemon...")
    os.makedirs("/tmp/nvidia-mps", exist_ok=True)
    os.makedirs("/tmp/nvidia-log", exist_ok=True)
    subprocess.run(["sudo", "nvidia-cuda-mps-control", "-d"], check=True)
    time.sleep(2)
    print("[MPS] Daemon running.")


def stop_mps():
    print("[MPS] Stopping nvidia-cuda-mps-control daemon...")
    proc = subprocess.Popen(["sudo", "nvidia-cuda-mps-control"], stdin=subprocess.PIPE, text=True)
    proc.communicate("quit\n")
    time.sleep(2)
    print("[MPS] Daemon stopped.")


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--n-trials", type=int, default=30)
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--seed", type=int, default=20261127)
    args = parser.parse_args()

    env = capture_env(device=args.device)          # before MPS starts: this creates a CUDA context
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    with open(RESULTS_DIR / f"env_mps_{ts}.json", "w", encoding="utf-8") as ef:
        json.dump(env, ef, indent=2)
    out_file = RESULTS_DIR / f"matrix_mps_{ts}.jsonl"

    print("=" * 68)
    print(" TASK 5: CUDA MULTI-PROCESS SERVICE (MPS) RECOVERY STUDY")
    print(f" n_trials={args.n_trials} | Device={args.device} | Output={out_file}")
    print("=" * 68)

    start_mps()

    mps_env = {
        **os.environ,
        "CUDA_MPS_PIPE_DIRECTORY": "/tmp/nvidia-mps",
        "CUDA_MPS_LOG_DIRECTORY": "/tmp/nvidia-log",
        "PYTORCH_NO_CUDA_MEMORY_CACHING": "1",
        "PYTHONIOENCODING": "utf-8",
    }

    configs = [
        {
            "name": "mps_baseline",
            "size_bytes": 1024 * 1024 * 1024,
            "exit_mode": "clean",
            "delay_s": 0.0,
            "alloc_style": "single",
            "probe_mode": "fixed_size",
            "probe_backend": "cupy",
            "victim_backend": "cupy",
            "mps_enabled": True,
        },
        {
            "name": "mps_probe_all_free_vram",
            "size_bytes": 1024 * 1024 * 1024,
            "exit_mode": "clean",
            "delay_s": 0.0,
            "alloc_style": "single",
            "probe_mode": "all_free",
            "probe_backend": "cupy",
            "victim_backend": "cupy",
            "mps_enabled": True,
        },
        {
            "name": "mps_exit_sigkill_all_free",
            "size_bytes": 1024 * 1024 * 1024,
            "exit_mode": "sigkill",
            "delay_s": 0.0,
            "alloc_style": "single",
            "probe_mode": "all_free",
            "probe_backend": "cupy",
            "victim_backend": "cupy",
            "mps_enabled": True,
        },
    ]

    import random
    import tempfile
    import shutil
    tmp_dir = Path(tempfile.mkdtemp(prefix="remanence_mps_"))
    plan = [(cfg, i) for i in range(args.n_trials) for cfg in configs]
    random.Random(args.seed).shuffle(plan)

    global_id = 0
    try:
        with open(out_file, "w", encoding="utf-8") as f:
            for cfg, trial_i in plan:
                    print(f"\n[{global_id + 1}/{len(plan)}] {cfg['name']} trial {trial_i}")
                    trial_record_path = str(tmp_dir / f"trial_{global_id}.json")
                    sentinel_path = Path(trial_record_path + ".ready")
                    if sentinel_path.exists():
                        sentinel_path.unlink()

                    init_rec = {
                        "trial_id": global_id,
                        "config_name": cfg["name"],
                        "config": cfg,
                        "env_manifest_hash": env["env_manifest_hash"],
                    }
                    with open(trial_record_path, "w", encoding="utf-8") as rf:
                        json.dump(init_rec, rf)

                    # Measure free VRAM before victim (nvidia-smi: no CUDA context)
                    free_before = free_vram_bytes_smi(args.device)

                    # Run victim
                    v_cmd = [
                        PYTHON, VICTIM_SCRIPT,
                        "--trial-record", trial_record_path,
                        "--size-bytes", str(cfg["size_bytes"]),
                        "--backend", cfg["victim_backend"],
                        "--exit-mode", cfg["exit_mode"],
                        "--alloc-style", cfg["alloc_style"],
                        "--trial-id", str(global_id),
                        "--device", str(args.device),
                    ]
                    try:
                        v_res = subprocess.run(v_cmd, env=mps_env, capture_output=True, text=True, timeout=300)
                        v_rc, v_out = v_res.returncode, v_res.stdout + v_res.stderr
                    except subprocess.TimeoutExpired:
                        v_rc, v_out = -1, "timeout"
                    # SIGKILL exit reports -9; that is the expected outcome, not a failure
                    v_ok = v_rc in (0, -9) if cfg["exit_mode"] == "sigkill" else v_rc == 0

                    # Run probe
                    p_cmd = [
                        PYTHON, PROBE_SCRIPT,
                        "--trial-record", trial_record_path,
                        "--size-bytes", str(cfg["size_bytes"]),
                        "--backend", cfg["probe_backend"],
                        "--probe-mode", cfg["probe_mode"],
                        "--trial-id", str(global_id),
                        "--device", str(args.device),
                    ]
                    try:
                        p_res = subprocess.run(p_cmd, env=mps_env, capture_output=True, text=True, timeout=900)
                        p_rc, p_out = p_res.returncode, p_res.stdout + p_res.stderr
                    except subprocess.TimeoutExpired:
                        p_rc, p_out = -1, "timeout"

                    with open(trial_record_path, encoding="utf-8") as rf:
                        rec = json.load(rf)

                    sr = rec.get("scan_result")
                    rec["victim_rc"] = v_rc
                    rec["probe_rc"] = p_rc
                    rec["victim_log_tail"] = v_out[-800:]
                    rec["probe_log_tail"] = p_out[-800:]
                    rec["trial_i_within_config"] = trial_i
                    rec["mps_enabled"] = True
                    rec["valid"] = bool(v_ok and p_rc == 0 and isinstance(sr, dict))
                    rec["invalid_reason"] = None if rec["valid"] else (
                        f"victim_rc={v_rc}" if not v_ok else f"probe_rc={p_rc}" if p_rc != 0 else "no_scan_result")
                    rec["free_vram_before_victim_bytes"] = free_before

                    sr = sr or {}
                    exact = sr.get("exact_block_matches", 0)
                    lr = sr.get("lr", 0.0)
                    print(f"  exact={exact} | LR={lr:.4f} | status={'OK' if rec['valid'] else 'INVALID ' + str(rec['invalid_reason'])}", flush=True)

                    f.write(json.dumps(rec) + "\n")
                    f.flush()
                    global_id += 1

    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        stop_mps()

    print("\n" + "=" * 68)
    print(f" Task 5 Complete: {global_id} trials executed under MPS.")
    print(f" Results written to: {out_file}")
    print("=" * 68)


if __name__ == "__main__":
    main()
