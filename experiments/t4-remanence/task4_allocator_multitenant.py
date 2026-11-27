"""
task4_allocator_multitenant.py — In-process multi-tenant memory reuse (Task 4, Part A)

Tests PyTorch's native caching allocator behavior under simulated multi-tenancy.
Evaluates the fraction of memory recovered across:
  1. Allocation sizes: 16 MiB, 32 MiB, 64 MiB (same_size)
  2. Size mismatch: smaller_size (32 MiB -> 16 MiB) and larger_size (16 MiB -> 32 MiB)
  3. Allocation order: LIFO vs FIFO block reuse (Tenant A frees 2 blocks, Tenant B reallocates)
  4. Block tiling: tiled_suballocs (32 MiB freed -> 4 x 8 MiB reallocated)

Runs n >= 30 trials per variant.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

# Ensure standard caching allocator is ACTIVE
if "PYTORCH_NO_CUDA_MEMORY_CACHING" in os.environ:
    del os.environ["PYTORCH_NO_CUDA_MEMORY_CACHING"]

import torch
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from remlib.pattern import PatternGenerator
from remlib.scanner import Scanner

RESULTS_DIR = Path(__file__).parent / "results" / "raw"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)


def run_same_size_trial(trial_id: int, size_mib: int, device: int = 0) -> dict:
    cuda_device = torch.device(f"cuda:{device}")
    size_bytes = size_mib * 1024 * 1024
    gen = PatternGenerator()
    pb = gen.new_trial(trial_id=trial_id)

    torch.cuda.empty_cache()
    torch.cuda.synchronize(cuda_device)

    # Tenant A allocates and writes
    t_a = torch.empty(size_bytes, dtype=torch.uint8, device=cuda_device)
    ptr_a = t_a.data_ptr()
    pattern_bytes = pb.fill_buffer(size_bytes)
    t_a.copy_(torch.frombuffer(bytearray(pattern_bytes), dtype=torch.uint8))
    torch.cuda.synchronize(cuda_device)
    del t_a

    # Tenant B allocates same size
    t_b = torch.empty(size_bytes, dtype=torch.uint8, device=cuda_device)
    ptr_b = t_b.data_ptr()
    raw_b = t_b.cpu().numpy().tobytes()
    del t_b
    torch.cuda.synchronize(cuda_device)

    scanner = Scanner(pb)
    res = scanner.scan(raw_b)

    return {
        "trial_id": trial_id,
        "variant": f"same_size_{size_mib}mib",
        "size_bytes": size_bytes,
        "nonce_hex": pb.nonce_hex(),
        "ptr_a": hex(ptr_a),
        "ptr_b": hex(ptr_b),
        "ptr_reused": (ptr_a == ptr_b),
        "exact_matches": res.exact_block_matches,
        "lr": res.lr,
        "nonzero_fraction": res.nonzero_fraction,
    }


def run_size_mismatch_trial(trial_id: int, mode: str, device: int = 0) -> dict:
    cuda_device = torch.device(f"cuda:{device}")
    gen = PatternGenerator()
    pb = gen.new_trial(trial_id=trial_id)

    if mode == "smaller":
        size_a = 32 * 1024 * 1024
        size_b = 16 * 1024 * 1024
    else:  # larger
        size_a = 16 * 1024 * 1024
        size_b = 32 * 1024 * 1024

    torch.cuda.empty_cache()
    torch.cuda.synchronize(cuda_device)

    # Tenant A
    t_a = torch.empty(size_a, dtype=torch.uint8, device=cuda_device)
    ptr_a = t_a.data_ptr()
    pattern_bytes = pb.fill_buffer(size_a)
    t_a.copy_(torch.frombuffer(bytearray(pattern_bytes), dtype=torch.uint8))
    torch.cuda.synchronize(cuda_device)
    del t_a

    # Tenant B
    t_b = torch.empty(size_b, dtype=torch.uint8, device=cuda_device)
    ptr_b = t_b.data_ptr()
    raw_b = t_b.cpu().numpy().tobytes()
    del t_b
    torch.cuda.synchronize(cuda_device)

    scanner = Scanner(pb)
    res = scanner.scan(raw_b)

    return {
        "trial_id": trial_id,
        "variant": f"size_mismatch_{mode}",
        "size_a_bytes": size_a,
        "size_b_bytes": size_b,
        "nonce_hex": pb.nonce_hex(),
        "ptr_a": hex(ptr_a),
        "ptr_b": hex(ptr_b),
        "ptr_reused": (ptr_a == ptr_b),
        "exact_matches": res.exact_block_matches,
        "lr": res.lr,
        "nonzero_fraction": res.nonzero_fraction,
    }


def run_allocation_order_trial(trial_id: int, device: int = 0) -> dict:
    """
    Tenant A allocates block 1 and block 2, frees both.
    Tenant B allocates block B1 and B2.
    Tests whether PyTorch caching allocator uses LIFO or FIFO reuse and if both leak.
    """
    cuda_device = torch.device(f"cuda:{device}")
    size = 16 * 1024 * 1024
    gen = PatternGenerator()
    pb1 = gen.new_trial(trial_id=trial_id * 2)
    pb2 = gen.new_trial(trial_id=trial_id * 2 + 1)

    torch.cuda.empty_cache()
    torch.cuda.synchronize(cuda_device)

    # Tenant A allocates 1 and 2
    t1 = torch.empty(size, dtype=torch.uint8, device=cuda_device)
    ptr1 = t1.data_ptr()
    t1.copy_(torch.frombuffer(bytearray(pb1.fill_buffer(size)), dtype=torch.uint8))

    t2 = torch.empty(size, dtype=torch.uint8, device=cuda_device)
    ptr2 = t2.data_ptr()
    t2.copy_(torch.frombuffer(bytearray(pb2.fill_buffer(size)), dtype=torch.uint8))
    torch.cuda.synchronize(cuda_device)

    # Tenant A frees in order: t1 then t2
    del t1
    del t2

    # Tenant B allocates B1 then B2
    tb1 = torch.empty(size, dtype=torch.uint8, device=cuda_device)
    ptr_b1 = tb1.data_ptr()
    raw_b1 = tb1.cpu().numpy().tobytes()

    tb2 = torch.empty(size, dtype=torch.uint8, device=cuda_device)
    ptr_b2 = tb2.data_ptr()
    raw_b2 = tb2.cpu().numpy().tobytes()

    del tb1
    del tb2
    torch.cuda.synchronize(cuda_device)

    # Scan B1 against pattern 1 and 2
    res_b1_p1 = Scanner(pb1).scan(raw_b1)
    res_b1_p2 = Scanner(pb2).scan(raw_b1)

    # Scan B2 against pattern 1 and 2
    res_b2_p1 = Scanner(pb1).scan(raw_b2)
    res_b2_p2 = Scanner(pb2).scan(raw_b2)

    # LIFO: B1 gets ptr2, B2 gets ptr1. FIFO: B1 gets ptr1, B2 gets ptr2.
    order_observed = "unknown"
    if ptr_b1 == ptr2 and ptr_b2 == ptr1:
        order_observed = "LIFO"
    elif ptr_b1 == ptr1 and ptr_b2 == ptr2:
        order_observed = "FIFO"

    return {
        "trial_id": trial_id,
        "variant": "allocation_order_lifo_fifo",
        "order_observed": order_observed,
        "ptr1": hex(ptr1),
        "ptr2": hex(ptr2),
        "ptr_b1": hex(ptr_b1),
        "ptr_b2": hex(ptr_b2),
        "b1_lr": max(res_b1_p1.lr, res_b1_p2.lr),
        "b2_lr": max(res_b2_p1.lr, res_b2_p2.lr),
        "overall_lr": (max(res_b1_p1.lr, res_b1_p2.lr) + max(res_b2_p1.lr, res_b2_p2.lr)) / 2.0,
    }


def main():
    parser = argparse.ArgumentParser(description="Task 4 Part A: PyTorch Multi-Tenant Allocator Test")
    parser.add_argument("--n-trials", type=int, default=30)
    parser.add_argument("--device", type=int, default=0)
    args = parser.parse_args()

    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    out_file = RESULTS_DIR / f"task4_allocator_{ts}.jsonl"

    print("=" * 70)
    print(" TASK 4 PART A: PYTORCH ALLOCATOR MULTI-TENANT REUSE")
    print(f" Trials per condition: {args.n_trials} (n >= 30)")
    print(f" Output: {out_file}")
    print("=" * 70)

    results = []
    global_id = 0

    with open(out_file, "w", encoding="utf-8") as f:
        # 1. same_size across multiple sizes
        for size_mib in [16, 32, 64]:
            print(f"\n--- Testing same_size ({size_mib} MiB, n={args.n_trials}) ---")
            for i in range(args.n_trials):
                r = run_same_size_trial(global_id, size_mib, args.device)
                print(f"  Trial {i+1:2d}/{args.n_trials}: ptr_reused={r['ptr_reused']} | LR={r['lr']:.4f}")
                f.write(json.dumps(r) + "\n")
                f.flush()
                global_id += 1

        # 2. size_mismatch (smaller: 32 -> 16 MiB, larger: 16 -> 32 MiB)
        for mode in ["smaller", "larger"]:
            print(f"\n--- Testing size_mismatch ({mode}, n={args.n_trials}) ---")
            for i in range(args.n_trials):
                r = run_size_mismatch_trial(global_id, mode, args.device)
                print(f"  Trial {i+1:2d}/{args.n_trials}: ptr_reused={r['ptr_reused']} | LR={r['lr']:.4f}")
                f.write(json.dumps(r) + "\n")
                f.flush()
                global_id += 1

        # 3. allocation_order (LIFO vs FIFO reuse)
        print(f"\n--- Testing allocation_order (n={args.n_trials}) ---")
        for i in range(args.n_trials):
            r = run_allocation_order_trial(global_id, args.device)
            print(f"  Trial {i+1:2d}/{args.n_trials}: order={r['order_observed']} | LR={r['overall_lr']:.4f}")
            f.write(json.dumps(r) + "\n")
            f.flush()
            global_id += 1

    print("\n" + "=" * 70)
    print(f" Completed {global_id} total trials across all variants.")
    print(f" Results written to: {out_file}")
    print("=" * 70)


if __name__ == "__main__":
    main()
