"""
victim.py — Cross-process victim: writes pattern to GPU VRAM, then exits.

Called by run_matrix.py for each trial. Receives configuration via CLI args
and a shared trial-record JSON file. The nonce is generated here (in the
victim process) and written to the trial record BEFORE signalling readiness.
The probe process reads the nonce from the trial record via the sentinel file.

Exit modes:
  clean     — normal Python sys.exit(0) after free()
  sigkill   — suicide via os.kill(os.getpid(), signal.SIGKILL)  [Linux/macOS]
  no_destroy — exit WITHOUT explicitly destroying the CUDA context (let it leak)
  hold      — hold allocation alive (concurrent test); terminated externally

Allocation styles:
  single   — one large cudaMalloc/torch.empty
  fragmented — many small allocations (4 KiB to 2 MiB)

Handshake protocol (TASK 2):
  After writing the trial record (nonce + timestamps + free-VRAM measurements),
  the victim creates a sentinel file  <trial_record>.ready
  The probe waits for this file before allocating.

Usage (invoked by run_matrix.py, not run manually):
  python victim.py \\
    --trial-record /tmp/trial_42.json \\
    --size-bytes 1073741824 \\
    --backend cupy \\
    --exit-mode clean \\
    --alloc-style single \\
    --device 0
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from remlib.allocator import GPUAllocator, AllocatorBackend
from remlib.pattern import PatternGenerator


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--trial-record", required=True, help="Path to JSON trial-record file.")
    p.add_argument("--size-bytes", type=int, required=True)
    p.add_argument("--backend", choices=["cupy", "torch", "auto"], default="auto")
    p.add_argument("--exit-mode", choices=["clean", "sigkill", "no_destroy", "hold"], default="clean")
    p.add_argument("--alloc-style", choices=["single", "fragmented"], default="single")
    p.add_argument("--trial-id", type=int, default=0)
    p.add_argument("--device", type=int, default=0)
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


def alloc_fragmented(size_bytes: int, backend: AllocatorBackend, device: int):
    """
    Allocate size_bytes via many small GPU buffers (4 KiB – 2 MiB),
    return list of (GPUAllocator, offset_in_overall_pattern).
    """
    import random
    chunk_sizes = [4096, 8192, 16384, 65536, 262144, 1048576, 2097152]
    allocators = []
    allocated = 0
    while allocated < size_bytes:
        remaining = size_bytes - allocated
        chunk = min(random.choice(chunk_sizes), remaining)
        if chunk < 4096:
            chunk = remaining  # last piece
        alloc = GPUAllocator(
            backend=backend,
            size_bytes=chunk,
            device_id=device,
        )
        allocators.append((alloc, allocated))
        allocated += chunk
    return allocators


def main() -> int:
    args = parse_args()

    if args.backend == "auto":
        try:
            import cupy  # noqa: F401
            backend = AllocatorBackend.CUPY
        except ImportError:
            backend = AllocatorBackend.TORCH
    else:
        backend = backend_enum(args.backend)

    # Force caching disabled for torch
    os.environ["PYTORCH_NO_CUDA_MEMORY_CACHING"] = "1"

    # Read trial record to get trial_id (orchestrator pre-writes it)
    trial_record_path = Path(args.trial_record)
    sentinel_path = Path(str(trial_record_path) + ".ready")

    with open(trial_record_path, encoding="utf-8") as f:
        trial_record = json.load(f)

    trial_id = trial_record.get("trial_id", args.trial_id)
    scanner_version_hash = get_scanner_version_hash()

    # --- Measure free VRAM before allocation ---
    free_vram_before = GPUAllocator.free_vram_bytes(args.device)

    # Generate pattern (nonce is generated HERE, in victim process only)
    gen = PatternGenerator()
    pb = gen.new_trial(trial_id=trial_id)
    nonce_hex = pb.nonce_hex()

    print(f"[VICTIM] Trial {trial_id} | Backend={backend.value} | "
          f"Size={args.size_bytes // 1024 // 1024} MiB | "
          f"ExitMode={args.exit_mode} | AllocStyle={args.alloc_style}")
    print(f"[VICTIM] Nonce: {nonce_hex}")
    print(f"[VICTIM] free_vram_before_alloc={free_vram_before // 1024 // 1024} MiB")

    alloc_start_ts = time.time()

    if args.alloc_style == "single":
        alloc = GPUAllocator(
            backend=backend,
            size_bytes=args.size_bytes,
            device_id=args.device,
        )
        # Chunked generation + copy (Amendment 003): same bytes as
        # fill_buffer(size), without holding the whole buffer in host RAM.
        alloc.write_pattern_stream(pb)
    else:
        # Fragmented: allocate everything first, then write each fragment's
        # slice of the logical pattern stream directly (O(fragment) per write,
        # previously O(offset + fragment), which made this config time out).
        frags = alloc_fragmented(args.size_bytes, backend, args.device)
        for frag_alloc, offset in frags:
            frag_alloc.write_at(0, pb.fill_range(offset, frag_alloc.size_bytes))

    # Synchronize to ensure GPU writes are complete
    try:
        if backend == AllocatorBackend.CUPY:
            import cupy
            cupy.cuda.Device(args.device).synchronize()
        else:
            import torch
            torch.cuda.synchronize(args.device)
    except Exception as e:
        print(f"[VICTIM] Warning: synchronize failed: {e}")

    alloc_end_ts = time.time()

    # --- Measure free VRAM after allocation (victim is holding it) ---
    free_vram_after = GPUAllocator.free_vram_bytes(args.device)

    print(f"[VICTIM] Pattern written and synchronized.")
    print(f"[VICTIM] alloc_start_ts={alloc_start_ts:.6f}")
    print(f"[VICTIM] alloc_end_ts={alloc_end_ts:.6f}")
    print(f"[VICTIM] free_vram_after_alloc={free_vram_after // 1024 // 1024} MiB")

    # For hold mode: this is when the victim is ready for the concurrent probe.
    victim_ready_ts = time.time()

    # Write nonce + all telemetry into trial record NOW, before writing sentinel
    trial_record["nonce_hex"] = nonce_hex
    trial_record["trial_id"] = trial_id
    trial_record["pattern_block_size"] = 64
    trial_record["victim_alloc_start_ts"] = alloc_start_ts
    trial_record["victim_alloc_end_ts"] = alloc_end_ts
    trial_record["victim_ready_ts"] = victim_ready_ts
    trial_record["victim_pid"] = os.getpid()
    trial_record["free_vram_before_victim_bytes"] = free_vram_before
    trial_record["free_vram_after_victim_alloc_bytes"] = free_vram_after
    trial_record["scanner_version_hash"] = scanner_version_hash

    with open(trial_record_path, "w", encoding="utf-8") as f:
        json.dump(trial_record, f)

    # Write sentinel AFTER trial record is fully flushed
    sentinel_path.write_text("ready", encoding="utf-8")
    print(f"[VICTIM] Trial record updated with nonce. Sentinel written.")
    print(f"[VICTIM] victim_ready_ts={victim_ready_ts:.6f}")

    # Exit according to mode
    if args.exit_mode == "hold":
        # Hold memory allocation alive for concurrent tests until terminated
        print("[VICTIM] Holding GPU memory allocation alive for concurrent probe...")
        try:
            while True:
                time.sleep(1)
        except (KeyboardInterrupt, SystemExit):
            pass
        return 0

    # For non-hold modes, record the actual exit timestamp
    victim_exit_ts = time.time()
    trial_record["victim_exit_ts"] = victim_exit_ts
    with open(trial_record_path, "w", encoding="utf-8") as f:
        json.dump(trial_record, f)

    print(f"[VICTIM] Exiting via mode: {args.exit_mode}")
    print(f"[VICTIM] victim_exit_ts={victim_exit_ts:.6f}")

    if args.exit_mode == "clean":
        if args.alloc_style == "single":
            alloc.free()
        else:
            for frag_alloc, _ in frags:
                frag_alloc.free()
        return 0

    elif args.exit_mode == "no_destroy":
        # Do NOT call free() — leave the CUDA context holding the allocation.
        # The process will exit and the OS/driver will clean up.
        # This is the "context left un-destroyed" variant.
        print("[VICTIM] Exiting WITHOUT freeing GPU memory (context leak mode).")
        return 0

    elif args.exit_mode == "sigkill":
        # Send SIGKILL to ourselves — OS will terminate us immediately.
        # Works on Linux/macOS; on Windows this is a no-op, use TerminateProcess.
        # NOTE: The trial record update above (victim_exit_ts) may or may not
        # have been written before the kill. The orchestrator must handle this.
        print("[VICTIM] Sending SIGKILL to self.")
        try:
            os.kill(os.getpid(), signal.SIGKILL)
        except (AttributeError, OSError):
            # Windows fallback
            import ctypes
            ctypes.windll.kernel32.TerminateProcess(
                ctypes.windll.kernel32.GetCurrentProcess(), 1
            )
        return 0  # unreachable

    return 0


if __name__ == "__main__":
    sys.exit(main())
