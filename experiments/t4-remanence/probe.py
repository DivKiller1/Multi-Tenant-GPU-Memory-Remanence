"""
probe.py — Cross-process probe: allocates GPU memory and scans for remanence.

Called by run_matrix.py for each trial. The probe waits for the victim's
sentinel file (trial_record.ready) before allocating, ensuring the victim
has committed its nonce and free-VRAM measurements.

Probe modes:
  fixed_size  — allocate exactly --size-bytes (same as victim, or custom)
  all_free    — allocate as much free VRAM as possible (ensures coverage of
                all physical pages the victim could have held)

Free-VRAM telemetry (TASK 2):
  Logs free VRAM before any probe allocation (free_vram_at_probe_start_bytes)
  and immediately after allocation (free_vram_at_probe_alloc_bytes).

Validity check (Amendment A):
  For concurrent trials: trial is VALID only if
    free_vram_before_victim - free_vram_at_probe_alloc >= 0.8 * victim_size_bytes.
  The probe logs its own free-VRAM measurements; the orchestrator computes
  the validity flag using the victim's pre-allocation measurement.

Usage (invoked by run_matrix.py):
  python probe.py \\
    --trial-record /tmp/trial_42.json \\
    --size-bytes 1073741824 \\
    --backend cupy \\
    --probe-mode fixed_size \\
    --device 0
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from remlib.allocator import GPUAllocator, AllocatorBackend
from remlib.pattern import PatternGenerator, PatternBlock
from remlib.scanner import Scanner


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--trial-record", required=True, help="Path to JSON trial-record file.")
    p.add_argument("--size-bytes", type=int, default=1 << 30)
    p.add_argument("--backend", choices=["cupy", "torch", "auto"], default="auto")
    p.add_argument("--probe-mode", choices=["fixed_size", "all_free"], default="fixed_size")
    p.add_argument("--trial-id", type=int, default=0)
    p.add_argument("--device", type=int, default=0)
    p.add_argument("--sentinel-timeout", type=float, default=60.0,
                   help="Max seconds to wait for victim sentinel file (default 60s).")
    return p.parse_args()


def backend_enum(s: str) -> AllocatorBackend:
    if s == "cupy":
        return AllocatorBackend.CUPY
    elif s == "torch":
        return AllocatorBackend.TORCH
    return AllocatorBackend.AUTO


def get_scanner_version_hash() -> str:
    """SHA-256 of remlib/scanner.py for provenance tracking."""
    scanner_path = Path(__file__).parent / "remlib" / "scanner.py"
    try:
        return hashlib.sha256(scanner_path.read_bytes()).hexdigest()
    except Exception:
        return "unavailable"


def alloc_all_free(backend: AllocatorBackend, device: int, reserve_bytes: int = 64 * 1024 * 1024) -> GPUAllocator:
    """
    Allocate as much free VRAM as possible (leaving a small reserve).
    Tries decreasing sizes until allocation succeeds.
    """
    free = GPUAllocator.free_vram_bytes(device)
    target = max(reserve_bytes, free - reserve_bytes)

    while target >= 1 * 1024 * 1024:  # minimum 1 MiB
        try:
            return GPUAllocator(backend=backend, size_bytes=target, device_id=device)
        except Exception:
            target = int(target * 0.9)

    raise RuntimeError("Could not allocate any meaningful GPU memory for probe.")


def wait_for_sentinel(sentinel_path: Path, timeout_s: float) -> bool:
    """Wait up to timeout_s for the victim's sentinel file to appear."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if sentinel_path.exists():
            return True
        time.sleep(0.05)
    return False


def main() -> int:
    args = parse_args()

    os.environ["PYTORCH_NO_CUDA_MEMORY_CACHING"] = "1"

    if args.backend == "auto":
        try:
            import cupy  # noqa: F401
            backend = AllocatorBackend.CUPY
        except ImportError:
            backend = AllocatorBackend.TORCH
    else:
        backend = backend_enum(args.backend)

    trial_record_path = Path(args.trial_record)
    sentinel_path = Path(str(trial_record_path) + ".ready")
    scanner_version_hash = get_scanner_version_hash()

    probe_start_ts = time.time()
    print(f"[PROBE] probe_start_ts={probe_start_ts:.6f}")

    # --- Wait for victim sentinel (TASK 2 handshake) ---
    # For non-concurrent trials the sentinel was already written by the time
    # the orchestrator starts the probe; this wait is essentially instant.
    sentinel_found = wait_for_sentinel(sentinel_path, args.sentinel_timeout)
    if not sentinel_found:
        print(f"[PROBE] WARNING: Sentinel not found after {args.sentinel_timeout}s. "
              "Proceeding without confirmed victim state.")

    # Read trial record AFTER sentinel (nonce guaranteed to be present now)
    with open(trial_record_path, encoding="utf-8") as f:
        trial_record = json.load(f)

    nonce_hex = trial_record.get("nonce_hex")
    victim_trial_id = trial_record.get("trial_id", args.trial_id)
    free_vram_before_victim = trial_record.get("free_vram_before_victim_bytes")
    victim_size_bytes = trial_record.get("config", {}).get("size_bytes", args.size_bytes)

    # --- Measure free VRAM at probe start (before any allocation) ---
    free_vram_at_probe_start = GPUAllocator.free_vram_bytes(args.device)
    print(f"[PROBE] free_vram_at_probe_start={free_vram_at_probe_start // 1024 // 1024} MiB")

    # Allocate uninitialized GPU memory
    if args.probe_mode == "all_free":
        print(f"[PROBE] Mode: all_free — allocating all available VRAM")
        alloc = alloc_all_free(backend, args.device)
    else:
        print(f"[PROBE] Mode: fixed_size — {args.size_bytes // 1024 // 1024} MiB")
        alloc = GPUAllocator(
            backend=backend,
            size_bytes=args.size_bytes,
            device_id=args.device,
        )

    probe_alloc_ts = time.time()
    actual_size = alloc.size_bytes

    # --- Measure free VRAM immediately after probe allocation ---
    free_vram_at_probe_alloc = GPUAllocator.free_vram_bytes(args.device)

    print(f"[PROBE] Allocated {actual_size // 1024 // 1024} MiB at ts={probe_alloc_ts:.6f}")
    print(f"[PROBE] free_vram_at_probe_alloc={free_vram_at_probe_alloc // 1024 // 1024} MiB")

    # --- Compute concurrent trial validity (Amendment A) ---
    valid = True
    invalid_reason = None
    experiment_type = trial_record.get("config", {}).get("exit_mode", "")

    if experiment_type == "concurrent":
        if free_vram_before_victim is not None:
            held_estimate = free_vram_before_victim - free_vram_at_probe_alloc
            required_held = int(0.8 * victim_size_bytes)
            if held_estimate < required_held:
                valid = False
                invalid_reason = (
                    f"concurrent_victim_not_holding: held_estimate={held_estimate // 1024 // 1024} MiB "
                    f"< required {required_held // 1024 // 1024} MiB (80% of {victim_size_bytes // 1024 // 1024} MiB)"
                )
                print(f"[PROBE] INVALID trial: {invalid_reason}")
            else:
                print(f"[PROBE] Concurrent validity check: PASS "
                      f"(held_estimate={held_estimate // 1024 // 1024} MiB >= "
                      f"required {required_held // 1024 // 1024} MiB)")
        else:
            valid = False
            invalid_reason = "concurrent_victim_not_holding: free_vram_before_victim not recorded"
            print(f"[PROBE] INVALID trial: {invalid_reason}")

    if nonce_hex:
        gen = PatternGenerator()
        pb = gen.from_nonce(nonce_hex, trial_id=victim_trial_id)
        scanner = Scanner(pb)
        print(f"[PROBE] Scanning with nonce {nonce_hex[:8]}... for exact matches")
    else:
        # No nonce: victim may have been SIGKILL'd before writing the record.
        # Do a scan with a fresh nonce — no exact matches expected,
        # but we still get nonzero_fraction and page metrics.
        # Mark trial INVALID for exact-match scoring purposes.
        print("[PROBE] WARNING: No nonce in trial record. Doing partial scan only.")
        valid = False
        invalid_reason = (invalid_reason or "") + " no_nonce_in_record"
        gen = PatternGenerator()
        pb = gen.new_trial(trial_id=0)
        scanner = Scanner(pb)

    # Stream chunks from GPU to scanner to keep host RAM strictly bounded
    print(f"[PROBE] Streaming {actual_size // 1024 // 1024} MiB from GPU to scanner...")
    result = scanner.scan_stream(alloc.read_back_chunks(), total_bytes=actual_size)
    alloc.free()
    scan_ts = time.time()

    victim_exit_ts = trial_record.get("victim_exit_ts", 0.0)
    delay_actual_s = probe_alloc_ts - victim_exit_ts if victim_exit_ts else None

    print(f"[PROBE] === SCAN RESULTS ===")
    print(f"  exact_block_matches:  {result.exact_block_matches}")
    print(f"  partial_matches_8b:   {result.partial_matches_8b}")
    print(f"  lr:                   {result.lr:.8f}")
    print(f"  nonzero_fraction:     {result.nonzero_fraction:.8f}")
    print(f"  nonzero_bytes:        {result.nonzero_bytes}")
    print(f"  pages_with_nonzero:   {result.pages_with_nonzero} / {result.total_pages}")
    print(f"  page_entropy_mean:    {result.page_entropy_mean:.4f} bits/byte")
    print(f"  delay_actual_s:       {delay_actual_s}")
    print(f"  valid:                {valid}")
    if invalid_reason:
        print(f"  invalid_reason:       {invalid_reason}")

    # Update trial record with probe results
    trial_record.update({
        "probe_start_ts": probe_start_ts,
        "probe_alloc_ts": probe_alloc_ts,
        "probe_scan_ts": scan_ts,
        "delay_actual_s": delay_actual_s,
        "probe_size_bytes": actual_size,
        "probe_backend": backend.value,
        "probe_mode": args.probe_mode,
        "probe_alloc_mode": args.probe_mode,  # Amendment B canonical field
        "probe_pid": os.getpid(),
        "free_vram_at_probe_start_bytes": free_vram_at_probe_start,
        "free_vram_at_probe_alloc_bytes": free_vram_at_probe_alloc,
        "scan_result": result.to_dict(),
        "scanner_version_hash": scanner_version_hash,
        "valid": valid,
        "invalid_reason": invalid_reason,
        "sentinel_found": sentinel_found,
    })

    with open(trial_record_path, "w", encoding="utf-8") as f:
        json.dump(trial_record, f, indent=2)

    print(f"[PROBE] Trial record updated: {trial_record_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
