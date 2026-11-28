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

---

## Results (added after the runs; the text above was not edited)
RTX 2050, Qwen2.5-0.5B-Instruct, n = 30 per row. Files: `results/live_*.jsonl`.

| Mode | Defence | Tenant data found in live blocks | Pre-set expectation | Verdict |
|---|---|---|---|---|
| `dynamic` | none | **0 / 30** | 0 (H3) | met |
| `dynamic` | TenantIsolation | **0 / 30** | 0 | met |
| `static_start` (reset at the start of the next request) | none | **30 / 30** | ≥ 27 (H4) | met |
| `static_start` | TenantIsolation | **30 / 30** | ≥ 27 (H4) | met |
| `static_end` (reset at the end of the request) | none | **0 / 30** | 0 (H5) | met |
| control, all three modes | none | **0 / 30** each | 0 | met |

* In `static_start`, every non-zero KV chunk sampled from A's run (about 20 per trial) was found in live allocated
  memory, in 73 live blocks totalling 11.1 MiB (the 48 key/value tensors of the 24 layers plus a few small buffers).
  TenantIsolation does not touch allocated blocks, so it makes no difference here. In the default dynamic mode only one 8 MiB
  non-weight block was live and held nothing of A's.
* The secret's token IDs were never found in live memory in any mode (0 trials): the input tensors are freed.
* Reading what this does and does not show. The finding is that a server which keeps a pre-allocated cache between tenants and
  clears it only at the start of the next request leaves the previous tenant's KV data in live memory for the whole gap, and that
  scrub-on-free cannot help because nothing is freed. It follows almost by construction from how such a cache works; the test
  confirms it with the real library and shows that clearing at the end of the request removes it. It says nothing about
  whether a particular server lets an attacker reach that memory (that needs code in the process, as in the B3 threat model).
* The static-mode controls are close to trivial: tenant A never touches the cache, so nothing is found.

## Harness bugs fixed during the runs (criteria unchanged)
1. `generate` with a static cache tried to compile with Triton (not available on Windows): compilation switched off (`disable_compile=True`).
2. `cache.reset()` was called outside inference mode and raised an error on the second trial: wrapped in `torch.inference_mode()`.
Partial result files from the failed attempts were deleted; every file above is a complete 30-trial run made with the final harness.
