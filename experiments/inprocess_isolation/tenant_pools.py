"""
tenant_pools.py — Per-tenant GPU memory pools, the alternative to scrub-on-switch.

Each tenant's requests allocate from that tenant's own torch.cuda.MemPool, so a
block freed by tenant A stays in A's pool and can only be reused by A. Nothing
is zeroed per request.

The catch: a pool holds its memory until it is released. Releasing (evicting an
idle tenant) returns the memory to the driver, and memory re-allocated by the
same process comes back unzeroed. So release() scrubs the pool's free blocks
first; scrub_on_release=False exists only to measure that risk.

    pools = TenantPools()
    with pools.request("tenant-a"):
        model.generate(...)
    pools.release("tenant-a")        # evict: scrub, then return memory

Requires torch.cuda.MemPool / torch.cuda.use_mem_pool (PyTorch >= 2.5, experimental).
"""

from __future__ import annotations

import gc
import time
from contextlib import contextmanager

import torch

from tenant_isolation import TenantIsolation, free_blocks


class TenantPools:
    def __init__(self, scrub_on_release: bool = True):
        self.pools: dict[str, torch.cuda.MemPool] = {}
        self.scrub_on_release = scrub_on_release
        self._iso = TenantIsolation(patch_empty_cache=False)
        self.stats: list[dict] = []

    @contextmanager
    def request(self, tenant: str):
        """Run one request with all its allocations in the tenant's own pool."""
        pool = self.pools.get(tenant)
        if pool is None:
            pool = self.pools[tenant] = torch.cuda.MemPool()
        try:
            with torch.cuda.use_mem_pool(pool):
                yield pool
        finally:
            gc.collect()

    def _pool_free_blocks(self, pool) -> list[tuple[int, int]]:
        """Free blocks that belong to this pool (segment_pool_id matches pool.id)."""
        pid = tuple(pool.id) if hasattr(pool, "id") else None
        out = []
        for seg in torch.cuda.memory_snapshot():
            if pid is not None and tuple(seg.get("segment_pool_id", ())) != pid:
                continue
            addr = int(seg["address"])
            for blk in seg["blocks"]:
                size = int(blk["size"])
                if blk["state"] == "inactive":
                    out.append((int(blk.get("address", addr)), size))
                addr += size
        return out

    def release(self, tenant: str) -> dict:
        """Evict a tenant: optionally scrub its pool's free blocks, then give the memory back."""
        pool = self.pools.pop(tenant, None)
        if pool is None:
            return {"tenant": tenant, "scrubbed_bytes": 0, "ms": 0.0}
        t0 = time.perf_counter()
        gc.collect()
        torch.cuda.synchronize()
        scrubbed = 0
        if self.scrub_on_release:
            import ctypes
            for addr, size in self._pool_free_blocks(pool):
                rc = self._iso._cudart.cudaMemset(ctypes.c_void_p(addr), 0, ctypes.c_size_t(size))
                if rc != 0:
                    raise RuntimeError(f"cudaMemset failed ({rc})")
                scrubbed += size
            torch.cuda.synchronize()
        del pool
        gc.collect()
        torch.cuda.empty_cache()
        st = {"tenant": tenant, "scrubbed_bytes": scrubbed, "ms": (time.perf_counter() - t0) * 1e3}
        self.stats.append(st)
        return st

    def reserved_bytes(self) -> int:
        return torch.cuda.memory_reserved()


__all__ = ["TenantPools", "free_blocks"]
