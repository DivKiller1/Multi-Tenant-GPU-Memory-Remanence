# Pre-registration: tenant data in memory that is still allocated (`live_buffers.py`)

**Date:** 2026-11-28. Fixed before any run.

## Question
TenantIsolation zeroes *freed* blocks. Does tenant data also sit in blocks that are still **allocated**
between two tenants' requests (so scrub-on-free cannot reach it), and can co-resident code read it?

Co-resident code needs no privilege to find such blocks: `torch.cuda.memory_snapshot()` lists every
segment and block with its address and state, and `cudaMemcpy` reads a device address.
The probe does exactly that: for every block in state `active_allocated` that does not overlap a model
parameter or buffer, copy it to the host and search it for tenant A's secret token IDs (int64) and for
64 KV-cache chunks sampled from A's run (same ground truth as `two_tenant_leak.py`).

## Cases (n = 30 trials each)
| Mode | What the server does |
|---|---|
| `dynamic` | HuggingFace default: a fresh `DynamicCache` per request, freed at the end |
| `static_start` | One `StaticCache` kept alive between requests, `reset()` (zero in place) at the **start** of the next request |
| `static_end` | Same, but `reset()` at the **end** of each request |
| `control` (any mode) | Tenant A never runs |

Run with defense `none` and with `scrub` (TenantIsolation).

## Hypotheses and pass criteria (fixed now)
* H3: `dynamic`, defense `none`: tenant data found in live non-weight blocks in **0/30** trials
  (everything per-request is freed, so nothing is left in allocated blocks).
* H4: `static_start`: A's KV chunks found in live blocks in **≥ 27/30** trials, with defense `none` **and**
  with `scrub` (TenantIsolation does not touch allocated blocks).
* H5: `static_end`: **0/30** (zeroing at request end closes it).
* Controls: **0/30** in every mode.

Anything else is reported as observed. "Found" means at least one sampled 64-byte KV chunk, or the secret
token-ID sequence, appears in the scanned live blocks.

## Limits
HuggingFace `generate` with one small model; static caches are one of several ways a server can hold
memory between requests (CUDA graph pools, library workspaces, prefix caches are not tested here). This
tests whether tenant data **persists in live memory**, not whether a given server exposes it to an attacker:
that needs code in the process (the B3 threat model).
