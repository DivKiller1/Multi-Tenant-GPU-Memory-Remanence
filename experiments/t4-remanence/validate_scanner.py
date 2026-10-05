"""
validate_scanner.py — Mandatory scanner validation (Step 2)

Must be run BEFORE any cross-process experiment. Fails loudly if controls fail.

Controls:
  1. Positive control (full): Write pattern, read back, confirm LR ≥ 0.99
  2. Positive control (planted): Plant pattern at 1% density at random offsets;
     confirm all planted offsets are recovered.
  3. Negative control: cudaMemset-zero a buffer; confirm LR = 0 and
     nonzero_fraction = 0.

Exit codes:
  0 — all controls passed; results written to results/raw/validation_<timestamp>.json
  1 — a control failed; do NOT proceed with the matrix

Usage:
    PYTORCH_NO_CUDA_MEMORY_CACHING=1 python validate_scanner.py [--backend cupy|torch] [--size-mb 256]
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from pathlib import Path

# Ensure remlib is importable from this directory
sys.path.insert(0, str(Path(__file__).parent))

from remlib.allocator import GPUAllocator, AllocatorBackend
from remlib.pattern import PatternGenerator, BLOCK_SIZE
from remlib.scanner import Scanner
from env_capture import capture_env

RESULTS_DIR = Path(__file__).parent / "results" / "raw"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

# Thresholds (pre-registered)
POS_FULL_LR_MIN = 0.99          # positive control: LR must be ≥ 0.99
NEG_LR_MAX = 0.0                # negative control: LR must be exactly 0
NEG_NONZERO_MAX = 0.0           # negative control: nonzero_fraction must be 0


def backend_from_str(s: str) -> AllocatorBackend:
    return AllocatorBackend.CUPY if s == "cupy" else AllocatorBackend.TORCH


def run_positive_control_full(
    backend: AllocatorBackend, size_bytes: int, trial_id: int = 1
) -> dict:
    """
    Write the full pattern into a GPU buffer and scan it in the same process.
    Expected: LR ≥ 0.99, exact_block_matches ≈ size_bytes / BLOCK_SIZE.
    """
    print(f"\n[VALIDATION] === Positive Control (full pattern, {size_bytes // 1024 // 1024} MiB) ===")
    gen = PatternGenerator()
    pb = gen.new_trial(trial_id=trial_id)
    print(f"  Nonce: {pb.nonce_hex()}")

    alloc = GPUAllocator(backend=backend, size_bytes=size_bytes)
    pattern_data = pb.fill_buffer(size_bytes)
    alloc.write(pattern_data)
    raw = alloc.read_back()
    alloc.free()

    scanner = Scanner(pb)
    result = scanner.scan(raw)

    expected_blocks = size_bytes // BLOCK_SIZE
    print(f"  Expected blocks: {expected_blocks}")
    print(f"  Exact matches:   {result.exact_block_matches}")
    print(f"  LR:              {result.lr:.6f}")
    print(f"  Nonzero frac:    {result.nonzero_fraction:.6f}")

    passed = (result.lr >= POS_FULL_LR_MIN) and (result.exact_block_matches >= expected_blocks * 0.99)
    print(f"  Status: {'PASS' if passed else 'FAIL'}")

    return {
        "control": "positive_full",
        "passed": passed,
        "lr": result.lr,
        "exact_block_matches": result.exact_block_matches,
        "expected_blocks": expected_blocks,
        "nonzero_fraction": result.nonzero_fraction,
        "size_bytes": size_bytes,
        "backend": backend.value,
        "nonce_hex": pb.nonce_hex(),
        "trial_id": trial_id,
    }


def run_positive_control_planted(
    backend: AllocatorBackend, size_bytes: int, trial_id: int = 2
) -> dict:
    """
    Plant the pattern at ~1% density at random (BLOCK_SIZE-aligned) offsets.
    Confirm scanner finds all planted offsets.
    """
    print(f"\n[VALIDATION] === Positive Control (planted 1%, {size_bytes // 1024 // 1024} MiB) ===")
    gen = PatternGenerator()
    pb = gen.new_trial(trial_id=trial_id)
    print(f"  Nonce: {pb.nonce_hex()}")

    # Build a zeroed buffer, then plant blocks at random positions
    n_blocks_total = size_bytes // BLOCK_SIZE
    n_to_plant = max(1, n_blocks_total // 100)  # ~1%
    print(f"  Total block slots: {n_blocks_total}, planting: {n_to_plant}")

    planted_positions = sorted(random.sample(range(n_blocks_total), n_to_plant))

    buf = bytearray(size_bytes)  # zeroed
    for pos in planted_positions:
        block = pb.make_block(pos)
        offset = pos * BLOCK_SIZE
        buf[offset : offset + BLOCK_SIZE] = block

    # Write to GPU and read back (tests write+read path)
    alloc = GPUAllocator(backend=backend, size_bytes=size_bytes)
    alloc.write(bytes(buf))
    raw = alloc.read_back()
    alloc.free()

    scanner = Scanner(pb, max_offsets=n_to_plant + 1000)
    result = scanner.scan(raw)

    recovered_positions = set(o // BLOCK_SIZE for o in result.exact_match_offsets)
    planted_set = set(planted_positions)
    all_found = planted_set.issubset(recovered_positions)
    false_positives = recovered_positions - planted_set

    print(f"  Planted:    {planted_positions[:10]}{'...' if len(planted_positions) > 10 else ''}")
    print(f"  Recovered:  {sorted(recovered_positions)[:10]}{'...' if len(recovered_positions) > 10 else ''}")
    print(f"  All found:  {all_found}")
    print(f"  False pos:  {len(false_positives)}")
    print(f"  LR:         {result.lr:.6f}")

    passed = all_found and len(false_positives) == 0
    print(f"  Status: {'PASS' if passed else 'FAIL'}")

    return {
        "control": "positive_planted",
        "passed": passed,
        "planted_count": n_to_plant,
        "recovered_count": len(recovered_positions & planted_set),
        "false_positives": len(false_positives),
        "all_planted_found": all_found,
        "lr": result.lr,
        "exact_block_matches": result.exact_block_matches,
        "size_bytes": size_bytes,
        "backend": backend.value,
        "nonce_hex": pb.nonce_hex(),
        "trial_id": trial_id,
    }


def run_negative_control(
    backend: AllocatorBackend, size_bytes: int, trial_id: int = 3
) -> dict:
    """
    Zero-fill a buffer via GPU memset, then scan.
    Expected: LR = 0.0, nonzero_fraction = 0.0, exact_block_matches = 0.
    """
    print(f"\n[VALIDATION] === Negative Control (zeroed buffer, {size_bytes // 1024 // 1024} MiB) ===")
    gen = PatternGenerator()
    pb = gen.new_trial(trial_id=trial_id)

    alloc = GPUAllocator(backend=backend, size_bytes=size_bytes)
    alloc.zero_fill()
    raw = alloc.read_back()
    alloc.free()

    scanner = Scanner(pb)
    result = scanner.scan(raw)

    print(f"  LR:              {result.lr}")
    print(f"  Exact matches:   {result.exact_block_matches}")
    print(f"  Nonzero frac:    {result.nonzero_fraction}")
    print(f"  Nonzero bytes:   {result.nonzero_bytes}")

    passed = (
        result.lr == NEG_LR_MAX
        and result.exact_block_matches == 0
        and result.nonzero_fraction == NEG_NONZERO_MAX
    )
    print(f"  Status: {'PASS' if passed else 'FAIL'}")
    if not passed:
        print(f"  [!] Non-zero bytes detected in explicitly zeroed buffer!")
        print(f"      This may indicate a hardware ECC scrubbing event or a bug.")

    return {
        "control": "negative_zeroed",
        "passed": passed,
        "lr": result.lr,
        "exact_block_matches": result.exact_block_matches,
        "nonzero_fraction": result.nonzero_fraction,
        "nonzero_bytes": result.nonzero_bytes,
        "size_bytes": size_bytes,
        "backend": backend.value,
        "nonce_hex": pb.nonce_hex(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate the remanence scanner before running the experiment matrix."
    )
    parser.add_argument(
        "--backend",
        choices=["cupy", "torch", "auto"],
        default="auto",
        help="GPU allocator backend to test (default: auto)",
    )
    parser.add_argument(
        "--size-mb",
        type=int,
        default=256,
        help="Buffer size in MiB for controls (default: 256)",
    )
    parser.add_argument(
        "--device",
        type=int,
        default=0,
        help="CUDA device index (default: 0)",
    )
    args = parser.parse_args()

    size_bytes = args.size_mb * 1024 * 1024
    backend_str = args.backend
    if backend_str == "auto":
        try:
            import cupy  # noqa: F401
            backend_str = "cupy"
        except ImportError:
            backend_str = "torch"
    backend = backend_from_str(backend_str)

    print("=" * 60)
    print(" GPU VRAM Remanence — Scanner Validation")
    print(f" Backend: {backend.value}, Size: {args.size_mb} MiB")
    print("=" * 60)

    # Capture environment first
    print("\n[VALIDATION] Capturing environment manifest...")
    env = capture_env(device=args.device)
    print(f"  GPU:     {env['gpu_name']}")
    print(f"  Driver:  {env['driver_version']}")
    print(f"  CUDA:    {env['cuda_runtime_version']}")
    print(f"  PyTorch: {env['pytorch_version']}")
    print(f"  CuPy:    {env['cupy_version']}")

    results = []
    all_passed = True

    # Run all three controls
    try:
        r1 = run_positive_control_full(backend, size_bytes, trial_id=1001)
        results.append(r1)
        if not r1["passed"]:
            all_passed = False
    except Exception as e:
        print(f"[VALIDATION] FATAL: Positive control (full) raised exception: {e}")
        all_passed = False
        results.append({"control": "positive_full", "passed": False, "error": str(e)})

    try:
        r2 = run_positive_control_planted(backend, size_bytes, trial_id=1002)
        results.append(r2)
        if not r2["passed"]:
            all_passed = False
    except Exception as e:
        print(f"[VALIDATION] FATAL: Positive control (planted) raised exception: {e}")
        all_passed = False
        results.append({"control": "positive_planted", "passed": False, "error": str(e)})

    try:
        r3 = run_negative_control(backend, size_bytes, trial_id=1003)
        results.append(r3)
        if not r3["passed"]:
            all_passed = False
    except Exception as e:
        print(f"[VALIDATION] FATAL: Negative control raised exception: {e}")
        all_passed = False
        results.append({"control": "negative_zeroed", "passed": False, "error": str(e)})

    # Summary
    print("\n" + "=" * 60)
    print(f" VALIDATION {'PASSED' if all_passed else 'FAILED'}")
    print("=" * 60)

    if not all_passed:
        print("\n[VALIDATION] !! DO NOT PROCEED WITH THE EXPERIMENT MATRIX !!")
        print("[VALIDATION] Fix the failing controls before running run_matrix.py")

    # Write results
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    out_path = RESULTS_DIR / f"validation_{ts}.json"
    output = {
        "validation_timestamp_utc": ts,
        "all_passed": all_passed,
        "backend": backend.value,
        "size_mb": args.size_mb,
        "env_manifest": env,
        "controls": results,
    }
    with open(out_path, "w") as f:
        json.dump(output, f, indent=2)
    print(f"\n[VALIDATION] Results written to: {out_path}")

    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
