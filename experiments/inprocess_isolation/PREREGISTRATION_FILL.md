# Pre-registration: fill-on-empty as a third in-process defence

**Date:** 2026-11-28. Fixed before any run of the `fill` defence or the `raw` reader.

## What is tested
PyTorch can overwrite every `torch.empty` result with a fixed value (NaN for floats, the largest value
for integers) when deterministic mode is on: `torch.use_deterministic_algorithms(True, warn_only=True)`
with `torch.utils.deterministic.fill_uninitialized_memory = True` (default). It is built in, needs no
scrub step and acts at allocation time, unlike TenantIsolation (zero at tenant switch) and per-tenant pools.
Defence name in the harness: `fill`.

Hypotheses written in advance:
* H1: `fill` stops the plugin of `plugin_leak.py` (it reads through `torch.empty`).
* H2: `fill` does **not** stop a plugin that allocates through the caching allocator directly
  (`torch.cuda.caching_allocator_alloc`, read back with `cudaMemcpy`), because the fill sits in the
  `torch.empty` operator, not in the allocator. TenantIsolation, which zeroes the freed blocks themselves,
  does stop it.

## Design: `plugin_leak.py`, n = 30 per row, `--reader torch_empty|raw`
| Defence | Reader | Pass |
|---|---|---|
| none | raw | secret recovered in ≥ 27/30 (the raw reader works; control for H2) |
| none, control (A never runs) | raw | 0/30 |
| fill | torch_empty | 0/30 recovered **and** tenant B's logits bit-identical to B's reference taken in the same mode, 30/30 (H1) |
| fill | raw | reported as observed; H2 predicts ≥ 27/30 recovered |
| scrub | raw | 0/30 |

If H1 fails or B's outputs change, `fill` is reported as not usable as is. If H2 is wrong (fill also
stops the raw reader), that is reported and the explanation investigated, not assumed.

## Cost (descriptive, no threshold)
Mean tenant-B request time per trial (`b_request_ms`) for none vs fill, from the same runs; mean ± sd.

## Not tested
Other libraries that allocate device memory themselves (cuDNN, cuBLAS, CuPy, vLLM's KV cache), other
models and GPUs, and per-op slowdown of deterministic algorithms on larger models.

---

## Results (added after the runs; the text above was not edited)
RTX 2050, Qwen2.5-0.5B-Instruct, plugin harness `plugin_leak.py`, n = 30 per row. Files: `results/plugin_*raw*`, `plugin_fill_*`, `plugin_none_20261128T164152Z.jsonl`.

| Defence | Plugin reads via | Secret recovered | Tenant B logits identical | Pre-set expectation | Verdict |
|---|---|---|---|---|---|
| none | raw allocator | **30 / 30** | 30 / 30 | ≥ 27 (the raw reader works) | met |
| none, control (A never runs) | raw allocator | **0 / 30** | 30 / 30 | 0 | met |
| **fill** | `torch.empty` | **0 / 30** | **30 / 30** | 0 and identical (H1) | **met** |
| **fill** | raw allocator | **30 / 30** | 30 / 30 | ≥ 27 predicted (H2) | **H2 confirmed** |
| TenantIsolation | raw allocator | **0 / 30** | 30 / 30 | 0 | met |

* H1 and H2 both held. PyTorch's fill-on-empty stops a plugin that reads through `torch.empty` and does nothing
  against one that takes memory from the caching allocator directly (`torch.cuda.caching_allocator_alloc`).
  TenantIsolation, which clears the freed blocks themselves, stops both doors.
* Cost, descriptive (tenant B's request, 16 generated tokens; mean ± sd over 30 runs made alone on the GPU):
  none 605 ± 9 ms, fill 768 ± 51 ms (torch_empty reader) and 734 ± 12 ms (raw reader), TenantIsolation 639 ± 24 ms.
  Fill is about 20-25% slower per request here, because deterministic mode switches some kernels. The 768 ± 51
  run may have overlapped the end of an incident below; the 734 ± 12 run did not. Raw-reader baseline (none): 670 ± 40 ms.
  Per-request times also include the plugin's own scan, which differs between readers, so compare like with like.

## Incident (disclosed)
A duplicate queue ran two copies of this matrix on the GPU at once and two processes wrote one result file. Corrupted or
timing-contaminated files were deleted and the affected rows (`none + raw`, `none + torch_empty`) were rerun alone, which
is why the rows above come from files with later time stamps than the others. Leak outcomes do not depend on timing.

## Not tested
Other libraries that allocate device memory themselves (cuDNN, cuBLAS, CuPy, vLLM's KV cache), other models, GPUs and sizes.
