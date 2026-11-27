# Task 4B: In-Process Tenant Leakage, Results and Pre-Registered Fix Criteria

**Date:** 2026-11-27
**Status:** Part B results are recorded below. The fix criteria in §4 were fixed **before** the mitigation was built.
**Platform:** NVIDIA GeForce RTX 2050 Laptop (4 GiB, Windows 11 WDDM, driver 621.24), torch 2.6.0+cu124, transformers 5.24.1, Qwen/Qwen2.5-0.5B-Instruct (fp16). PyTorch caching allocator ON (default).

## 1. Question
When two tenants are served by **one** inference process, is Tenant A's data (a) present in memory later handed to other code, (b) exposed through normal generation, and (c) readable by co-resident code that reads uninitialised memory?

## 2. Method
* **Tenant A:** chat prompt `My bank account PIN is <secret>...`. The secret is 4×4 random alphanumerics, fresh per trial. A's request runs `generate` (32 tokens, KV cache on) and is then freed, as a server does at request end.
* **Presence** (`two_tenant_leak.py`): allocate `torch.empty` tensors that re-acquire the allocator's free blocks, then search for A's secret token-ID sequence (int64) and 64 sampled 64-byte KV-cache chunks.
  * Small-pool blocks (requests ≤ 1 MiB) are requested in ≤ 1 MiB pieces. An earlier probe requested whole blocks, was served from the large pool, and missed them; that run was a probe bug and is excluded (`results/smoke/`).
* **Exposure via the API:** Tenant B's greedy logits (16 tokens, fixed prompt) are compared bit for bit with a reference captured before any tenant ran.
* **Exposure via co-resident code** (`plugin_leak.py`): during B's request, a "plugin" allocates int64 scratch buffers (16–512 tokens, 8 each) with `torch.empty`, decodes them with the tokenizer, and checks whether A's secret appears **verbatim**.
* **Conditions:** `none` (normal server), `empty_cache` (`torch.cuda.empty_cache()` after A, the obvious fix), `control` (A never runs). n = 30 each.

## 3. Results (n = 30 per condition)

| Condition | Secret token IDs present | KV chunks recovered | Secret read **verbatim** by plugin | B logits bit-identical |
|---|---|---|---|---|
| `none` | 30/30 | 100% in 30/30 | **30/30** | 30/30 |
| `empty_cache` | 30/30 | mean 68% (17–100%) | **30/30** | 30/30 |
| `control` | 0/30 | — | 0/30 | 30/30 |

Raw files: `results/twotenant_*_2026112*.jsonl`, `results/plugin_*_2026112*.jsonl`.

**Findings.**
1. Inside one serving process, the previous tenant's prompt tokens and KV cache are present in memory handed to later allocations: 100% of trials.
2. `torch.cuda.empty_cache()` does **not** remove it. Memory returned to the driver and re-allocated *within the same process* comes back unzeroed, consistent with the T4 `same_process_reuse` control (LR = 1.000).
3. Normal generation does not expose it: B's outputs are bit-identical in 90/90 trials.
4. Co-resident code needs only `torch.empty` and a read before write to recover the previous tenant's prompt **as plain text** in 30/30 trials, with or without `empty_cache`.

**Framing decision (decision gate):** this is a demonstrated exploit path for an attacker with code execution *inside* the serving process (plugin, tool, custom op, or a bug that reads uninitialised memory). It is **not** an attack available to an ordinary API client. The mitigation is presented as closing this path.

## 4. Pre-registered success criteria for the mitigation
A tenant-isolation layer passes if, rerunning **both** harnesses unchanged except for enabling the layer (n = 30 per condition `none` and `empty_cache`):
1. Secret recovered verbatim by the plugin: **0/30**.
2. Secret token-ID hits and KV chunks found by the presence probe: **0 in 30/30**.
3. Tenant B's logits bit-identical to the reference: **30/30** (the layer must not change model outputs).
4. Overhead is reported, not thresholded: per-switch scrub latency vs freed bytes, and p50/p95 request latency and throughput under a two-tenant Locust load (3 repeats, mean ± sd).

## 5. Limitations
Single small model and a single consumer GPU. Not yet tested on vLLM/TGI, which manage KV memory differently (paged blocks). The plugin models a buggy or malicious in-process component; it is not an end-to-end remote exploit.
