"""
test_pattern_fastpath.py — Equivalence + speed check for Amendment 003.

Verifies that the vectorised pattern generator and chunked GPU writes produce
exactly the bytes the original pre-registered generator produced, then times
generation.  Run before any rerun of size_85pct_vram / alloc_fragmented:

    python test_pattern_fastpath.py            # CPU checks + GPU round trip
    python test_pattern_fastpath.py --no-gpu   # CPU checks only

Exits non-zero on any mismatch.
"""

from __future__ import annotations

import argparse
import os
import random
import sys
import time
from pathlib import Path

os.environ.setdefault("PYTORCH_NO_CUDA_MEMORY_CACHING", "1")
sys.path.insert(0, str(Path(__file__).parent))

from remlib.pattern import PatternGenerator, BLOCK_SIZE
from remlib.scanner import Scanner

MiB = 1024 * 1024


def check(cond: bool, msg: str) -> None:
    print(("  PASS  " if cond else "  FAIL  ") + msg)
    if not cond:
        sys.exit(1)


def cpu_checks(rng: random.Random) -> None:
    print("[1] fill_buffer == reference (whole buffers)")
    pb = PatternGenerator().new_trial(trial_id=rng.randrange(1 << 63))
    for size in [0, 1, 63, 64, 65, 4096, 1_000_003, 4 * MiB + 17]:
        check(pb.fill_buffer(size) == pb.fill_buffer_reference(size), f"size={size}")

    print("[2] fill_range == reference slice (random, incl. unaligned offsets)")
    ref = pb.fill_buffer_reference(8 * MiB)
    for _ in range(200):
        off = rng.randrange(0, 8 * MiB)
        length = rng.randrange(0, 8 * MiB - off + 1)
        if pb.fill_range(off, length) != ref[off:off + length]:
            check(False, f"offset={off} length={length}")
    check(True, "200 random (offset, length) pairs")

    print("[3] fragmented layout reassembles to the reference stream")
    total, frags, pos = 4 * MiB, [], 0
    sizes = [4096, 8192, 16384, 65536, 262144, 1048576, 2097152]
    while pos < total:
        n = min(rng.choice(sizes), total - pos)
        frags.append(pb.fill_range(pos, n))
        pos += n
    check(b"".join(frags) == ref[:total], f"{len(frags)} fragments")

    print("[4] scanner sees every block of the fast buffer")
    buf = pb.fill_buffer(MiB)
    res = Scanner(pb).scan(buf)
    check(res.exact_block_matches == MiB // BLOCK_SIZE and res.lr == 1.0,
          f"exact_block_matches={res.exact_block_matches}, lr={res.lr}")

    print("[5] generation speed")
    t = time.perf_counter(); pb.fill_buffer_reference(64 * MiB); t_ref = time.perf_counter() - t
    t = time.perf_counter(); pb.fill_range(0, 64 * MiB); t_new = time.perf_counter() - t
    print(f"        64 MiB: reference {t_ref:.2f}s, fast {t_new:.3f}s "
          f"({t_ref / t_new:.0f}x); projected 11.3 GiB: "
          f"{t_ref * 11.3 * 16:.0f}s -> {t_new * 11.3 * 16:.1f}s")


def gpu_checks(rng: random.Random) -> None:
    from remlib.allocator import GPUAllocator, AllocatorBackend
    print(f"[6] GPU round trip via write_pattern_stream / write_at")
    pb = PatternGenerator().new_trial(trial_id=rng.randrange(1 << 63))
    size = 256 * MiB + 4096
    ref = pb.fill_range(0, size)

    alloc = GPUAllocator(AllocatorBackend.AUTO, size_bytes=size)
    print(f"        backend={alloc.backend.value}")
    t = time.perf_counter()
    alloc.write_pattern_stream(pb, chunk_bytes=7 * MiB + 13)  # odd chunks hit boundaries
    t_write = time.perf_counter() - t
    check(alloc.read_back() == ref, f"{size // MiB} MiB streamed write ({t_write:.2f}s)")
    alloc.free()

    off = 3 * MiB + 4096
    frag = GPUAllocator(AllocatorBackend.AUTO, size_bytes=MiB)
    frag.write_at(0, pb.fill_range(off, MiB)); frag.synchronize()
    check(frag.read_back() == ref[off:off + MiB], "fragment written at stream offset")
    frag.free()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-gpu", action="store_true")
    ap.add_argument("--seed", type=int, default=20261126)
    args = ap.parse_args()
    rng = random.Random(args.seed)
    cpu_checks(rng)
    if not args.no_gpu:
        gpu_checks(rng)
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
