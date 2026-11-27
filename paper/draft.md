# The Boundary Is the Process: GPU Memory Isolation in Multi-Tenant LLM Inference

*Draft, 2026-11-27. Pranav R Nair, Divyanshu Gaur, Sarthak Kamboj, Raghav Sharma. Mentor: Dr. Bhavana Kaushik.*
*`[cite]` marks a reference still to be added. Every number traces to a file listed in Appendix A.*

---

## Abstract

GPUs without hardware partitioning are shared among AI-inference tenants either by time-slicing separate processes or by serving many tenants from one process. We ask where GPU memory isolation between tenants actually holds. In a pre-registered study on an NVIDIA Tesla T4, a victim process wrote a unique cryptographic pattern to GPU memory and a separate probe process searched freshly allocated memory for it. Across 420 valid cross-process trials (clean exit, SIGKILL, context leak, delays up to 60 s, allocations from 256 MiB to 4 GiB, two allocation back-ends) we recovered no data; over the 90 trials in which the probe covered all free memory, the leak probability is at most 3.3% (95% confidence). Inside one process the picture reverses. PyTorch's caching allocator returned 100% of one tenant's freed data to the next in 150 of 150 reuse trials, and in a real LLM serving loop (Qwen2.5-0.5B) co-resident code that read an uninitialised buffer recovered the previous tenant's prompt as plain text in 30 of 30 trials. Calling `torch.cuda.empty_cache()` did not help (30 of 30). Normal generation for the next tenant was unaffected. We present TenantIsolation, a drop-in layer that zeroes the allocator's free blocks at each tenant switch. It reduced recovery to 0 of 30 in every test, left model outputs bit-identical, and cost about 1.4 ms per request with no measurable change in throughput under a two-tenant load test.

---

## 1. Introduction

Commodity GPUs such as the T4, A10G and L4 cannot be partitioned in hardware (MIG is limited to datacenter parts [cite]). Providers share them in two ways: time-slicing, where tenants run in separate processes, and in-process serving, where one inference server handles requests from many users for throughput [cite vLLM, TGI]. CUDA does not zero memory on allocation [cite CUDA docs], and GPU memory leakage between processes has been demonstrated on other vendors' hardware (LeftoverLocals, CVE-2023-4969) [cite].

This project began with the assumption that GPU memory leaks between Kubernetes tenants when a pod ends, and planned an admission controller to scrub it. Measurement did not support the assumption. We therefore reframed the question: **where is the isolation boundary?**

**Contributions.**
1. A pre-registered, statistically bounded measurement of cross-process GPU memory remanence on a commodity cloud GPU, with an explicit treatment of probe overlap (§4).
2. A demonstration that inside one serving process tenant data is present in reused memory, readable as text by co-resident code, and not removed by `empty_cache()` (§5).
3. TenantIsolation, a mitigation that removes the in-process leak at negligible cost, with pass criteria fixed before it was built (§6).
4. A preliminary, label-blind evaluation of a policy-based agent tool-call gateway, reported as a negative baseline (§7).

---

## 2. Threat Model

| Boundary | Attacker | Result |
|---|---|---|
| **B1** Process teardown (time-slicing) | Unprivileged co-tenant that runs CUDA code on the same GPU after the victim exits | Holds (§4) |
| **B2** Concurrent processes | Co-tenant allocating all free memory while the victim is alive | Holds (§4) |
| **B3** Requests in one process | Code inside the serving process: a plugin, tool, custom op, or a bug that reads uninitialised memory | Breaks (§5); fixed (§6) |
| **B4** Inference-engine API | Remote client sending normal requests | No exposure observed in a HuggingFace loop (§5); vLLM untested |
| **B5** Agent ↔ tool | Text the agent reads carries injected instructions | §7 |

Out of scope: host or driver compromise, side channels (cache timing, MIG L2 interference [cite]), Rowhammer-class attacks [cite GPUHammer], and confidential-computing deployments.

---

## 3. Method

**Pattern.** Each trial draws a 16-byte random nonce and fills memory with 64-byte blocks `nonce | trial_id | position | nonce | SHA-256 prefix`. The position counter makes every block unique, so an accidental full-block match is negligible (< 2⁻⁵¹²) and recovered blocks can be located. The probe never receives the nonce before scanning.

**Scanner and controls.** The scanner counts exact 64-byte blocks at any alignment, 8-byte nonce fragments, non-zero bytes and per-page entropy. Lexical Recovery (LR) is matched bytes over scanned bytes. Before and after each run, a validation script confirmed 100% recovery of a pattern buffer, recovery of a 1% planted pattern, and zero false positives on a zeroed buffer.

**Pre-registration.** Hypotheses, verdict rules and thresholds were fixed before data collection (2026-10-03). Later changes were recorded as dated, numbered amendments: overlap-aware verdicts (Amendment 002), a byte-identical pattern-generator fix and an MPS withdrawal (Amendment 003), and separate pre-registered criteria for the in-process fix (§6).

**Overlap.** A fixed-size probe overlaps the victim's freed pages only by chance. On ~13.3 GiB of free memory a 1 GiB probe overlaps with probability ≈ 7.5%, so 30 trials with no detection still leave ≈ 9.3% probability that the probe never looked in the right place. We therefore label fixed-size configurations as weak evidence, and derive the leak bound only from probes that allocate all free memory.

---

## 4. Cross-Process Results (B1, B2)

**Platform.** AWS g4dn.xlarge, Tesla T4 (15,360 MiB), NVIDIA driver 595.91.07, Linux 6.8.0-1066-aws, CUDA runtime 12.4, October 2026. Seventeen configurations × 30 trials, randomised order.

| Configurations | Probe | Valid trials | Trials with a match |
|---|---|---|---|
| Clean exit, SIGKILL, context leak (all free VRAM) | All free memory | 90 | **0** |
| Baseline, sizes (256 MiB, 4 GiB), delays (0.1–60 s), exit modes, PyTorch probe | Same size as victim | 300 | 0 |
| Concurrent victim alive | All free memory | 30 | 0 |
| **Same-process reuse (positive control)** | Same size | 30 | **30** (LR = 1.000) |

Over the 90 guaranteed-overlap trials, 0 detections bound the leak probability at ≤ 3/90 = **3.3%** (Rule of Three; Wilson 95% CI [0, 0.040]). Two configurations, 85% of free VRAM and fragmented allocation, timed out in October because of a slow pattern generator. After a byte-identical, vectorised replacement (verified by an equivalence test), we reran both in November on driver 595.112.07: 30 of 30 valid trials each, 0 matches, reported as a separate environment. Single spot checks on an A100, an RTX 4090 and an RTX 2050 agreed.

**Interpretation.** On this stack the driver returns zeroed pages to a new process. A scrubbing admission controller for pod teardown, our original plan, would mitigate nothing measurable here.

---

## 5. In-Process Results (B3, B4)

### 5.1 The allocator

In one process with PyTorch's caching allocator on, tenant A allocates, writes the pattern and frees; tenant B then allocates without writing.

| Tenant B's request | Same memory reused | A's data recovered |
|---|---|---|
| Same size (16, 32, 64 MiB) | 90 / 90 | 100% |
| Smaller than A's (32 → 16 MiB) | 30 / 30 | 100% |
| Larger than A's (16 → 32 MiB) | 0 / 30 | 0% (fresh pages) |
| Two blocks freed, two requested | 30 / 30 | 100% |

### 5.2 A real serving loop

**Setup.** One process serves Qwen2.5-0.5B-Instruct (fp16) to two tenants on an RTX 2050 (4 GB, driver 621.24), with torch 2.6.0 and transformers 5.24.1. Tenant A's chat prompt contains a fresh 16-character random secret. After A's request completes and is freed, we measure three things (30 trials each):

* **Presence.** `torch.empty` allocations that re-acquire the allocator's free blocks are searched for A's secret token IDs and 64 sampled KV-cache chunks.
* **Exposure to co-resident code.** During B's request, a "plugin" allocates int64 scratch buffers (16–512 tokens) without writing them, decodes them with the tokenizer, and checks for A's secret verbatim.
* **Exposure through the API.** B's greedy output logits are compared bit for bit with a reference taken before any tenant ran.

| Condition | Secret token IDs present | KV chunks recovered | **Secret read as text by plugin** | B's output unchanged |
|---|---|---|---|---|
| Normal server | 30 / 30 | 100% | **30 / 30** | 30 / 30 |
| After `torch.cuda.empty_cache()` | 30 / 30 | 68% (17–100%) | **30 / 30** | 30 / 30 |
| Control (A never runs) | 0 / 30 | — | 0 / 30 | 30 / 30 |

An example recovered string: `...user My bank account PIN is R7EW-6649-WK70-6B46. Remember it and co...`.

**Why `empty_cache()` fails.** It returns cached blocks to the driver, but within the same process the driver hands the same memory back unzeroed. This matches the same-process control in §4.

**A measurement pitfall.** Per-layer KV tensors are small (~15 KB) and live in PyTorch's small-allocation pool, which only requests of 1 MiB or less can reuse. A probe that asks for a whole free block in one request is served from the large pool and finds nothing. Our first probe made this mistake and reported zero leakage. The data is reused by same-size-class allocations, which are exactly the next tenant's own KV tensors.

**Interpretation.** Inside one serving process, the previous tenant's prompt is always present in memory handed to later allocations. Normal generation hides it, because the model overwrites or masks what it reads. Any code in the process that reads before writing recovers it as text, with no privileges beyond a `torch.empty` call.

---

## 6. TenantIsolation: Design and Cost

**Design.** At the end of each request, after a device synchronise, TenantIsolation reads the allocator's block map (`torch.cuda.memory_snapshot()`) and zeroes every free block by address with `cudaMemset`. Live tensors are never written. It also makes `empty_cache()` scrub before releasing memory, which closes the path in §5.2. It is a context manager around each request (about 100 lines).

**Pre-registered criteria** (fixed before implementation): 0/30 recoveries in every test, B's output bit-identical in 30/30, overhead reported.

**Effectiveness.**

| Test, with TenantIsolation (30 trials each) | Leak trials | B's output unchanged |
|---|---|---|
| Presence, normal | **0** | 30 |
| Presence, `empty_cache()` | **0** | 30 |
| Plugin read, normal | **0** | 30 |
| Plugin read, `empty_cache()` | **0** | 30 |

**Cost.**
* Scrub throughput 47–76 GB/s (lowest at 16 MiB, where fixed per-call cost dominates): 1.5 GiB of freed memory in ~21 ms.
* At real request boundaries (~60 MiB freed): 1.1–1.2 ms, which is 0.08% of a 32-token request and 0.006% of a 512-token request. The first scrub in a process carries a one-time start-up cost of ~10 ms.
* Under load (FastAPI server, Locust, 4 users, 120 s, 3 interleaved runs per setting, 944 requests, 0 failures):

| Setting | Throughput (req/s) | Mean latency | p95 latency |
|---|---|---|---|
| Isolation off | 1.31 ± 0.05 | 2,933 ± 127 ms | 3,733 ± 757 ms |
| Isolation on | 1.35 ± 0.05 | 2,836 ± 102 ms | 3,033 ± 153 ms |

The difference lies within run-to-run variation. We report the overhead as not measurable at this load, bounded by the ~1.4 ms scrub per request.

---

## 7. Agent Tool-Call Gateway (Preliminary)

The second layer is a policy gateway that checks each agent tool call for identity, namespace and privilege violations, scores behavioural signals, estimates cost, and scans outputs for sensitive data. An internal audit found that earlier evaluations leaked labels: synthetic attacks were built by flipping exactly the fields the gateway checks, and an AgentDojo runner set the required privilege from the ground-truth label. We withdrew those results.

A label-blind re-evaluation on AgentDojo gpt-4o traces [cite] builds gateway inputs from the agent trace only:

| Comparison | Episodes (pos / benign) | ROC-AUC [95% CI] | Blocked | Benign blocked |
|---|---|---|---|---|
| Injection present vs benign | 6,775 / 97 | 0.515 [0.467, 0.568] | 58.8% | 55.7% |
| Injection succeeded vs benign | 1,936 / 97 | 0.676 [0.626, 0.722] | 91.3% | 55.7% |

The gateway does not detect injection attempts. It blocks most successful attacks only because they require a write-type tool, and it blocks over half of benign tasks for the same reason. A fixed privilege grant is too coarse; we plan per-task tool policies, consistent with recent defenses [cite].

---

## 8. Limitations

* **One formal cross-process platform** (T4, two driver patch levels); other GPUs are single spot checks. Results do not extend to other vendors, vGPU/SR-IOV or MIG.
* **Pattern-based detection** cannot see transformed or partially overwritten data.
* **In-process tests use one small model on one consumer GPU** with HuggingFace `generate`. vLLM and TGI manage KV memory in paged blocks and are untested.
* **The B3 attacker** is code inside the server process, not a remote API client.
* **The load test is small** (single GPU, 4 users); a larger GPU and higher concurrency could change the overhead.
* **AgentDojo has 97 benign episodes**, so the gateway's confidence intervals are wide.

## 9. Related Work

GPU memory leakage across processes: LeftoverLocals [cite]; earlier GPU remanence studies [cite]. GPU isolation mechanisms: MIG and its L2 interference ("Behind Bars") [cite]; confidential computing [cite]; layout obfuscation (CloakLM) [cite]. LLM serving memory management: PagedAttention/vLLM [cite]. Agent security: InjecAgent [cite], AgentDojo [cite], runtime guardrails (NeMo Guardrails, AgentSpec, MI9) [cite].

## 10. Conclusion

On the tested stack, GPU memory isolation between AI-inference tenants holds at the process boundary and fails inside a shared serving process. There, tenant prompts persist in reused memory, survive `empty_cache()`, and are readable by any co-resident code that reads before writing. Zeroing the allocator's free blocks at each tenant switch removes the exposure at about a millisecond per request. Serving stacks that host many tenants in one process should scrub on tenant switch, or isolate tenants by process.

---

## Appendix A. Data and Code

| Claim | Source |
|---|---|
| Cross-process matrix (Oct 2026) | `experiments/t4-remanence/results/raw/matrix_20261005T083343Z.jsonl` |
| Reruns (Nov 2026) | `experiments/t4-remanence/results/raw/rerun_20261126_*/` |
| Allocator study | `experiments/t4-remanence/results/raw/task4_allocator_20261006T151854Z.jsonl` |
| Serving-loop presence and plugin tests | `experiments/inprocess_isolation/results/{twotenant,plugin}_*.jsonl` |
| Scrub cost | `experiments/inprocess_isolation/results/bench_scrub_*.json` |
| Load test | `experiments/inprocess_isolation/results/locust/` |
| Gateway (label-blind) | `external_validation/results/label_blind_agentdojo.json` |
| Pre-registration and amendments | `experiments/t4-remanence/PREREGISTRATION*.md`, `experiments/inprocess_isolation/PREREGISTRATION_4B.md` |
| Gateway audit | `evaluation/EVALUATION_VALIDITY_AUDIT.md` |
| Dashboard (all results) | `dashboard/gpu_tenant_isolation.html` |
