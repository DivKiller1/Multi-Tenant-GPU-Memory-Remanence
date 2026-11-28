"""
defenses.py — One interface over the in-process defenses, so every harness tests
them identically.

    d = make_defense("pools")
    with d.tenant("a"):  ... tenant A's request ...
    d.end_request("a")
    d.release("a")       # the "empty_cache" condition: A's memory leaves the cache
    with d.tenant("b"):  ... tenant B / plugin ...

Defenses:
  none           shared caching allocator, nothing done
  scrub          TenantIsolation: zero free blocks at request end; scrub before empty_cache
  pools          per-tenant MemPool; release scrubs the pool, then returns its memory
  pools_noscrub  per-tenant MemPool; release returns memory WITHOUT scrubbing (risk check)
  fill           PyTorch built-in: torch.empty results are overwritten (deterministic mode); see PREREGISTRATION_FILL.md
"""

from __future__ import annotations

from contextlib import nullcontext

import torch

DEFENSES = ["none", "scrub", "pools", "pools_noscrub", "fill"]


class _None:
    name = "none"

    def tenant(self, t):
        return nullcontext()

    def end_request(self, t):
        pass

    def release(self, t):
        torch.cuda.empty_cache()

    def end_trial(self):
        """Harness hook: reset per-trial state that would otherwise accumulate across trials."""
        pass


class _Scrub(_None):
    name = "scrub"

    def __init__(self):
        from tenant_isolation import TenantIsolation
        self.iso = TenantIsolation()            # also patches empty_cache to scrub first

    def end_request(self, t):
        self.iso.scrub(reason=f"end:{t}")


class _Fill(_None):
    """torch.empty fills with NaN / max-int instead of returning stale memory. Acts in the operator,
    not in the allocator: allocations that do not go through torch.empty are not covered."""
    name = "fill"

    def __init__(self):
        import os
        os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")     # needed by deterministic cuBLAS
        torch.use_deterministic_algorithms(True, warn_only=True)
        torch.utils.deterministic.fill_uninitialized_memory = True


class _Pools(_None):
    def __init__(self, scrub_on_release: bool):
        from tenant_pools import TenantPools
        self.pools = TenantPools(scrub_on_release=scrub_on_release)
        self.name = "pools" if scrub_on_release else "pools_noscrub"

    def tenant(self, t):
        return self.pools.request(t)

    def release(self, t):
        self.pools.release(t)

    def end_trial(self):
        # Tenant B is the probe side of the experiment. Its pool would otherwise keep every
        # probe allocation from every trial (pools never share freed memory), filling the GPU.
        # Releasing it (scrubbed unless pools_noscrub) gives each trial the same starting state.
        self.pools.release("b")


def make_defense(name: str):
    if name == "none":
        return _None()
    if name == "scrub":
        return _Scrub()
    if name == "pools":
        return _Pools(scrub_on_release=True)
    if name == "pools_noscrub":
        return _Pools(scrub_on_release=False)
    if name == "fill":
        return _Fill()
    raise ValueError(f"unknown defense {name!r}; choose from {DEFENSES}")
