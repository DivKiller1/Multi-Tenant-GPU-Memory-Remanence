"""
tenant_isolation.py — Drop-in tenant isolation for PyTorch serving processes.

Problem (PREREGISTRATION_4B.md): when a request ends, its tensors go back to
PyTorch's caching allocator with their contents intact, and the next tenant's
allocations (or any co-resident code) receive them. torch.cuda.empty_cache() does
not help: within the same process, memory handed back to the driver returns
unzeroed.

Fix: scrub on tenant switch. At the end of each request, zero every free
("inactive") block the allocator holds, by address, with cudaMemset, before that
memory can be reused or released. Live tensors are never touched.

    from tenant_isolation import TenantIsolation
    iso = TenantIsolation()          # also patches torch.cuda.empty_cache to scrub first
    with iso.request("tenant-a"):
        model.generate(...)
    # on exit: all freed memory is zeroed

Only free blocks are written, and only after a device synchronize, so in-flight
work and live tensors are unaffected.
"""

from __future__ import annotations

import ctypes
import glob
import os
import sys
import time
from contextlib import contextmanager

import torch


def _load_cudart():
    """Load the same CUDA runtime library torch uses."""
    lib_dir = os.path.join(os.path.dirname(torch.__file__), "lib")
    if sys.platform == "win32":
        cands = glob.glob(os.path.join(lib_dir, "cudart64_*.dll"))
    else:
        site = os.path.dirname(os.path.dirname(torch.__file__))
        cands = (glob.glob(os.path.join(lib_dir, "libcudart.so*")) +
                 glob.glob(os.path.join(site, "nvidia", "cuda_runtime", "lib", "libcudart.so*")))
    names = cands + (["libcudart.so.12", "libcudart.so"] if sys.platform != "win32" else [])
    for name in names:
        try:
            lib = ctypes.CDLL(name)
            lib.cudaMemset.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t]
            lib.cudaMemset.restype = ctypes.c_int
            return lib
        except OSError:
            continue
    raise RuntimeError("could not load the CUDA runtime library used by torch")


def free_blocks(device: int | None = None) -> list[tuple[int, int]]:
    """(address, size) of every inactive block in the caching allocator."""
    out = []
    for seg in torch.cuda.memory_snapshot():
        if device is not None and seg.get("device", device) != device:
            continue
        addr = int(seg["address"])
        for blk in seg["blocks"]:
            size = int(blk["size"])
            if blk["state"] == "inactive":
                out.append((int(blk.get("address", addr)), size))
            addr += size
    return out


class TenantIsolation:
    def __init__(self, patch_empty_cache: bool = True, enabled: bool = True):
        self.enabled = enabled
        self._cudart = _load_cudart()
        self.stats: list[dict] = []
        if patch_empty_cache and enabled:
            self._orig_empty_cache = torch.cuda.empty_cache

            def safe_empty_cache():
                self.scrub(reason="empty_cache")
                self._orig_empty_cache()

            torch.cuda.empty_cache = safe_empty_cache

    def scrub(self, reason: str = "switch") -> dict:
        """Zero every free block the allocator holds. Returns timing stats."""
        if not self.enabled:
            return {"reason": reason, "blocks": 0, "bytes": 0, "ms": 0.0}
        t0 = time.perf_counter()
        torch.cuda.synchronize()              # no pending frees or in-flight kernels
        blocks = free_blocks()
        total = 0
        for addr, size in blocks:
            rc = self._cudart.cudaMemset(ctypes.c_void_p(addr), 0, ctypes.c_size_t(size))
            if rc != 0:
                raise RuntimeError(f"cudaMemset failed (error {rc}) at {hex(addr)} size {size}")
            total += size
        torch.cuda.synchronize()
        st = {"reason": reason, "blocks": len(blocks), "bytes": total,
              "ms": (time.perf_counter() - t0) * 1e3}
        self.stats.append(st)
        return st

    @contextmanager
    def request(self, tenant: str = ""):
        """Run one tenant's request; scrub freed memory when it ends."""
        try:
            yield
        finally:
            import gc
            gc.collect()                       # drop the request's Python references
            self.scrub(reason=f"end:{tenant}")
