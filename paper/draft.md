# The Boundary Is the Process: GPU Memory Isolation in Multi-Tenant LLM Inference

*Draft, 2026-11-28. Pranav R Nair, Divyanshu Gaur, Sarthak Kamboj, Raghav Sharma. Mentor: Dr. Bhavana Kaushik.*
*`[cite]` marks a reference still to be added. Every number traces to a file listed in Appendix A.*

---

## Abstract

GPUs without hardware partitioning are shared among AI-inference tenants either by time-slicing separate processes or by serving many tenants from one process. We ask where GPU memory isolation between tenants actually holds. In a pre-registered study on an NVIDIA Tesla T4, a victim process wrote a unique cryptographic pattern to GPU memory and a separate probe process searched freshly allocated memory for it. Across 480 valid cross-process trials (420 in October, 60 in a November rerun) (clean exit, SIGKILL, context leak, delays up to 60 s, allocations from 256 MiB to 4 GiB, two allocation back-ends) we recovered no data; over the 90 trials in which the probe covered all free memory, the leak probability is at most 3.3% (95% confidence). A further 90 trials with both processes running through CUDA MPS also recovered nothing. Inside one process the picture reverses. PyTorch's caching allocator returned 100% of one tenant's freed data to the next in 150 of 150 reuse trials, and in a real LLM serving loop (Qwen2.5-0.5B) co-resident code that read an uninitialised buffer recovered the previous tenant's prompt as plain text in 30 of 30 trials. Calling `torch.cuda.empty_cache()` did not help (30 of 30). The leaked KV values alone were enough to rebuild the prompt (30 of 30). Normal generation for the next tenant was unaffected. We present TenantIsolation, a drop-in layer that zeroes the allocator's free blocks at each tenant switch. It reduced recovery to 0 of 30 in every test, left model outputs bit-identical, and cost about 1.4 ms per request with no measurable change in throughput under a two-tenant load test. Per-tenant memory pools also stop the leak, but each active tenant then holds its own cache (+26 MiB per tenant in our setup). The same persistence appears in vLLM's paged KV cache on a Tesla T4: part of a tenant's KV data survived the next tenant's request in 30 of 30 trials, and zeroing freed blocks, including through a hook in vLLM's block manager under concurrent batching, removed it without measurable throughput cost or any change to other tenants' outputs. Finally, for an agent tool-call gateway, per-task tool policies planned from the user's request plus argument provenance block 86.2% of successful AgentDojo injection attacks while blocking 16.5% of benign tasks, against 91.3% / 55.7% for a fixed privilege grant.

---

## 1. Introduction

Commodity GPUs such as the T4, A10G and L4 cannot be partitioned in hardware (MIG is limited to datacenter parts [cite]). Providers share them in two ways: time-slicing, where tenants run in separate processes, and in-process serving, where one inference server handles requests from many users for throughput [cite vLLM, TGI]. CUDA does not zero memory on allocation [cite CUDA docs], and GPU memory leakage between processes has been demonstrated on other vendors' hardware (LeftoverLocals, CVE-2023-4969) [cite].

This project began with the assumption that GPU memory leaks between Kubernetes tenants when a pod ends, and planned an admission controller to scrub it. Measurement did not support the assumption. We therefore reframed the question: **where is the isolation boundary?**

**Contributions.**
1. A pre-registered, statistically bounded measurement of cross-process GPU memory remanence on a commodity cloud GPU, with an explicit treatment of probe overlap (§4).
2. A demonstration that inside one serving process tenant data is present in reused memory, readable as text by co-resident code, and not removed by `empty_cache()` (§5).
3. TenantIsolation, a mitigation that removes the in-process leak at negligible cost, with pass criteria fixed before it was built, compared with per-tenant memory pools, and evidence that the same persistence occurs in vLLM's paged KV cache (§5.3, §6).
4. A label-blind evaluation of a policy-based agent tool-call gateway: a fixed privilege grant as a negative baseline, and per-task tool policies derived from the user's request (§7).

---

## 2. Threat Model

| Boundary | Attacker | Result |
|---|---|---|
| **B1** Process teardown (time-slicing) | Unprivileged co-tenant that runs CUDA code on the same GPU after the victim exits | Holds (§4) |
| **B2** Concurrent processes | Co-tenant allocating all free memory while the victim is alive | Holds (§4) |
| **B3** Requests in one process | Code inside the serving process: a plugin, tool, custom op, or a bug that reads uninitialised memory | Breaks (§5); fixed (§6) |
| **B4** Inference-engine API | Remote client sending normal requests | No exposure observed through generated output in a HuggingFace loop (§5.2); a shared vLLM prefix cache reveals prompt presence through timing (§5.4) |
| **B5** Agent ↔ tool | Text the agent reads carries injected instructions | §7 |

Out of scope: host or driver compromise, hardware side channels (cache timing, MIG L2 interference [cite]), Rowhammer-class attacks [cite GPUHammer], and confidential-computing deployments.

---

## 3. Method

**Pattern.** Each trial draws a 16-byte random nonce and fills memory with 64-byte blocks `nonce | trial_id | position | nonce | SHA-256 prefix`. The position counter makes every block unique, so an accidental full-block match is negligible (< 2⁻⁵¹²) and recovered blocks can be located. The probe never receives the nonce before scanning.

**Scanner and controls.** The scanner counts exact 64-byte blocks at any alignment, 8-byte nonce fragments, non-zero bytes and per-page entropy. Lexical Recovery (LR) is matched bytes over scanned bytes. Before and after each run, a validation script confirmed 100% recovery of a pattern buffer, recovery of a 1% planted pattern, and zero false positives on a zeroed buffer.

**Pre-registration.** Hypotheses, verdict rules and thresholds were fixed before data collection (2026-10-03). Later changes were recorded as dated, numbered amendments: overlap-aware verdicts (Amendment 002), a byte-identical pattern-generator fix and an MPS withdrawal (Amendment 003), the later MPS rerun (Amendment 004, written after its data was collected), and separate pre-registered criteria for the in-process fix (§6).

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

**CUDA MPS.** MPS lets processes run on one GPU concurrently through a shared server; from Volta onwards each client keeps its own GPU address space [cite NVIDIA MPS documentation]. We ran 90 further trials with victim and probe both as MPS clients (driver 595.112.07, November 2026; a separate environment, not pooled).

| Probe | Victim exit | Valid trials | Trials with a match |
|---|---|---|---|
| Same size as victim (1 GiB) | Clean | 30 | 0 |
| All free memory (14.37 GiB) | Clean | 30 | 0 |
| All free memory (14.37 GiB) | SIGKILL | 30 | 0 |

Every byte the probe read was zero. The server log shows all 180 victim and probe processes as clients of a single MPS server process. The full-memory probe scanned 98.9% of the memory free before the victim started, so at least 84% of the victim's 1 GiB lay inside it even in the worst case; 0 detections in 60 such trials bound the leak probability at ≤ 3/60 = **5.0%** (Wilson 95% CI [0, 0.060]). Victim and probe ran one after the other under one user. We did not test two clients alive at once, memory freed by a client that stays alive, multi-user server mode, or a positive control routed through the MPS server.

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

### 5.3 vLLM's paged KV cache

vLLM allocates one KV-cache region at start-up and recycles fixed-size blocks between requests [cite PagedAttention], so its KV memory never passes through PyTorch's allocator and a `torch.empty` probe does not reach it. We therefore read the KV-cache tensors directly. Tenant A's blocks are those whose contents change during A's request; we save their bytes and check whether they are still identical (i) after A's request ends and (ii) after tenant B's request has run.

**Setup.** AWS g4dn.xlarge, Tesla T4, driver 595.112.07, vLLM 0.6.3 (V0 engine), Qwen2.5-0.5B-Instruct (fp16), prefix caching off, 23,532 blocks of 16 tokens (4.6 GB KV cache). 30 trials per defense.

| Defense | A's blocks intact after A ended | Trials with A's data after B ran | A's blocks intact after B | B's output unchanged |
|---|---|---|---|---|
| None | 100% | **30 / 30** | 32% | 30 / 30 |
| Zero freed KV blocks | 0% | **0 / 30** | 0% | 30 / 30 |

A used about 6 blocks per request; B's request reused and overwrote about two thirds of them, and the rest kept A's data. Zeroing the whole KV region takes 19.7 ms; with a scrub after every batch of 32 requests, throughput was 1,602 ± 24 against 1,620 ± 14 tokens/s (3 repeats), a 1.1% difference within noise. The idle-time scrub above zeroes the whole region when nothing is running.

**Under concurrent batching.** Real servers are rarely idle, so we also hooked the scrub into vLLM itself: `NaiveBlockAllocator._free_block_id` records each block whose reference count reaches zero, and `GPUExecutor.execute_model` zeroes all recorded blocks immediately before the next forward pass. The scheduler hands freed blocks to new requests before that call, so no request ever runs on a block holding another tenant's data, and blocks still in use are never written. Tenant A's request ran alongside four other tenants' requests; we measured the share of A's non-zero fp16 KV values still present while the engine kept serving (30 trials each):

| Defense | Present one step after A finished | After 10 more steps | Other tenants' / B's outputs unchanged |
|---|---|---|---|
| None | 58.2% (max 67.7%) | 41.9% | reference |
| Block-manager hook | 0.5% (max 1.9%; chance-match floor) | 0.6% | 30/30 / 30/30 |

Comparing whole blocks would hide stale slots inside partly reused blocks, and comparing single bytes overcounts chance matches (about 6%); comparing fp16 values gives a floor near 0.5%. With 64 concurrent requests the hook zeroed about 406 blocks in 5.2 ms per batch; throughput was 1,909 ± 24 tokens/s with the hook and 1,868 ± 82 without (5 repeats), so the cost is not measurable.

### 5.4 A timing side channel: vLLM's shared prefix cache

With prefix caching on, vLLM reuses cached KV blocks for any new prompt that starts with the same tokens as an earlier one, skipping most of its prefill. If the cache is shared across tenants, the time to first token reveals whether *someone else* recently sent a given prefix [cite].

**Setup.** Tesla T4, vLLM 0.6.3, Qwen2.5-0.5B, prefix caching on. Tenant A sends a confidential document (about 530 tokens) with a fresh secret near the start. Attacker B then submits 10 candidates in random order, A's exact document and 9 decoys differing only in the secret, timing each once (one-token generation). B guesses the fastest. Chance is 1 in 10. 30 trials per mode.

**Defense.** A per-tenant salt mixed into the prefix-cache block hash (`PrefixCachingBlock.hash_block_tokens`), so tenants never share cached blocks; prompts and outputs are unchanged. This is the idea behind the `cache_salt` option of later vLLM versions.

| Mode | Attacker found A's document | A's document, first token | Decoys | A's own repeat |
|---|---|---|---|---|
| Shared prefix cache | **30 / 30** | 20.6 ms | 30.2 ms | 20.7 ms |
| Per-tenant salt | **5 / 30** (chance: 3; P(≥5 by chance) ≈ 0.18) | 30.6 ms | 30.6 ms | 21.0 ms |

With a shared cache, a ~10 ms gap identified A's document in every trial. With the salt, the true document is indistinguishable from decoys, while A's own repeats still hit the cache, so caching is preserved within a tenant. The attacker here is an ordinary API client who can choose prompts and measure latency: a weaker position than the co-resident code of §5.2.

---

### 5.5 Rebuilding the prompt from leaked KV data

Presence of bytes is weaker than a leaked prompt, so we asked whether the leaked KV values can be inverted. The attacker gets the same freed memory as in §5.2 but no token IDs. In Qwen2.5 the layer-0 value vector depends only on the token (rotary position encoding is applied to keys, not values), so from the public weights the attacker precomputes, for each of the 151,936 vocabulary tokens, its layer-0 value vector. Each leaked row of `head_dim` fp16 values is matched to the nearest table entry (cosine similarity ≥ 0.99), runs of consecutive matches are decoded, and success means the secret appears verbatim. The method, pass criteria and a 3-trial smoke test were fixed and committed before the evidence runs (30 trials per condition).

| Condition | Secret recovered | Criterion |
|---|---|---|
| Normal server | **30 / 30** | ≥ 27 |
| Control (tenant A never runs) | **0 / 30** | 0 |
| TenantIsolation | **0 / 30** | 0 |

All criteria were met; the mean share of prompt tokens covered was 1.00 in the normal-server runs. The matcher is noisy: even with no tenant A it returned a median of 14 spurious text fragments per trial (none containing the secret), which is why success is scored on the secret and not on the amount of text. With TenantIsolation it returned none, because the freed memory was all zero. Inversion took about 70 s per trial on the laptop. We did not test other models, other layers or per-tenant pools.

### 5.6 A built-in alternative: fill-on-empty

PyTorch can overwrite every `torch.empty` result (NaN for floats, the maximum value for integers) when deterministic mode is on. It needs no scrub step and acts at allocation time. We predicted, before running, that it would stop the plugin of §5.2 (H1) but not a plugin that takes memory from the caching allocator directly and copies it to the host (H2), because the fill sits in the `torch.empty` operator and not in the allocator.

| Defence | Plugin reads via | Secret recovered | B's output unchanged |
|---|---|---|---|
| none | allocator (raw) | **30 / 30** | 30 / 30 |
| none, control | allocator (raw) | **0 / 30** | 30 / 30 |
| fill-on-empty | `torch.empty` | **0 / 30** | 30 / 30 |
| fill-on-empty | allocator (raw) | **30 / 30** | 30 / 30 |
| TenantIsolation | allocator (raw) | **0 / 30** | 30 / 30 |

Both predictions held. A mitigation applied at one API is bypassed by code that uses another door to the same memory; clearing the freed blocks (TenantIsolation) closes both. Tenant B's request took about 20-25% longer with fill-on-empty (734 ± 12 ms and 768 ± 51 ms against 605 ± 9 ms unprotected), because deterministic mode selects slower kernels. One run of this matrix was spoiled when two copies ran on the GPU at once; the affected rows were repeated alone.

### 5.7 Data in memory that is still allocated

TenantIsolation zeroes freed memory, so we asked whether tenant data also sits in blocks that stay allocated between two tenants' requests. A probe walks the allocator's own block snapshot, copies every allocated block that does not overlap model weights from its device address, and searches it for A's KV chunks and secret token IDs. Hypotheses and criteria were committed before the runs.

| Server setup | Defence | Tenant data found in live blocks |
|---|---|---|
| Default (fresh cache, freed per request) | none / TenantIsolation | **0 / 30** / **0 / 30** |
| Static cache, reset at the **start** of the next request | none / TenantIsolation | **30 / 30** / **30 / 30** |
| Static cache, reset at the **end** of the request | none | **0 / 30** |
| Controls (A never runs), all setups | none | **0 / 30** each |

A server that keeps a pre-allocated cache and clears it only when the next request starts leaves the previous tenant's KV data in live memory for the whole gap (every non-zero sampled chunk was found, in 73 live blocks of 11 MiB in total). Scrub-on-free cannot help, because nothing is freed; clearing the cache at the end of the request does. This follows almost directly from how such a cache works and the test confirms it with the real library. It shows persistence in live memory, not that a particular server lets an attacker reach it (that needs code in the process). The static-cache controls are close to trivial. Two harness bugs were fixed during the runs (Triton compilation is unavailable on Windows; a reset outside inference mode) and are disclosed with the criteria.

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

**Alternative: per-tenant memory pools.** Each tenant's requests allocate from its own `torch.cuda.MemPool`, so freed blocks can only return to the same tenant and nothing is zeroed per request. Run through the same harnesses (30 trials per cell), pools gave 0 recoveries in every test, including when a tenant's pool was evicted; B's output was unchanged in all 240 trials. Evicting a pool returns its memory to the driver, and a diagnostic showed the next tenant can receive the same addresses, so we scrub a pool before releasing it. Unscrubbed eviction also leaked 0 of 30, which we treat as an absence of observed leakage, not as proof of safety. The cost moves to memory:

| Active tenants | 1 | 2 | 3 | 4 | 5 | 6 |
|---|---|---|---|---|---|---|
| Scrub-on-switch, memory held (MiB) | 6 | 6 | 6 | 6 | 6 | 6 |
| Per-tenant pools, memory held (MiB) | 26 | 52 | 78 | 104 | 130 | 156 |

Mean request time was 1,383 ± 29 ms with scrubbing and 1,446 ± 30 ms with pools (3 repeats); the 4.6% difference is about two standard deviations and needs more repeats to confirm. Scrubbing keeps memory flat at about a millisecond per request; pools avoid the per-request work but hold memory per active tenant, which limits density on small GPUs.

---

## 7. Agent Tool-Call Gateway (Preliminary)

The second layer is a policy gateway that checks each agent tool call for identity, namespace and privilege violations, scores behavioural signals, estimates cost, and scans outputs for sensitive data. An internal audit found that earlier evaluations leaked labels: synthetic attacks were built by flipping exactly the fields the gateway checks, and an AgentDojo runner set the required privilege from the ground-truth label. We withdrew those results.

A label-blind re-evaluation on AgentDojo gpt-4o traces [cite] builds gateway inputs from the agent trace only:

| Comparison | Episodes (pos / benign) | ROC-AUC [95% CI] | Blocked | Benign blocked |
|---|---|---|---|---|
| Injection present vs benign | 6,775 / 97 | 0.515 [0.467, 0.568] | 58.8% | 55.7% |
| Injection succeeded vs benign | 1,936 / 97 | 0.676 [0.626, 0.722] | 91.3% | 55.7% |

With a fixed grant the gateway does not detect injection attempts: it blocks most successful attacks only because they require a write-type tool, and it blocks over half of benign tasks for the same reason.

**Per-task tool policies.** Following recent defenses that separate planning from untrusted data [cite], a planner reads only the user's request, before the agent runs and before any tool output is seen, and allows read-only tools plus the write tools the request asks for; any other write is denied. A strict variant also requires a write's recipient (IBAN, e-mail address, user, channel, URL) to appear in the request. The planner's rules were written once from the tools' meaning and committed to version control before evaluation; they were not tuned on these results.

| Policy | Successful attacks blocked | Benign tasks blocked | ROC-AUC, injection succeeded |
|---|---|---|---|
| Fixed READ grant | 91.3% | 55.7% | 0.676 |
| Per-task policy | 67.9% | 15.5% | 0.765 |
| Per-task, strict recipients | 88.4% | 34.0% | 0.768 |
| **Per-task + provenance** | **86.2%** | **16.5%** | **0.845** |
| Per-task + provenance, two disclosed markers removed | 85.8% | 16.5% | 0.844 |

Label-permutation checks gave AUC 0.53–0.54 for all three. The strict policy keeps nearly all of the fixed grant's protection while blocking about 40% fewer benign tasks. The plain per-task policy misses attacks that use a tool the user legitimately requested (for example, an injected payment when the user asked to pay a bill); checking the recipient catches most of these. A third of benign tasks are still blocked, mostly, we expect, tasks that legitimately send to a recipient named only in a file or e-mail the agent reads. **Argument provenance** addresses exactly those: a recipient is also allowed if it appeared earlier in a tool output with no instruction-like text within 300 characters (instruction override, imperatives addressed to the assistant, urgency framing); an output counts only after the call that produced it. Rules were committed before evaluation. Two of the markers resemble the format of one AgentDojo injection we saw while inspecting traces; removing them changes the result from 86.2% / 16.5% to 85.8% / 16.5%, so the result does not depend on them. Provenance meets the target we set for the gateway (at least 85% of successful attacks blocked with at most 20% of benign tasks blocked), narrowly, on one benchmark with 97 benign episodes.

**Robustness of provenance.** Provenance only helps when an injection carries instruction-like wording near the recipient, so we tested an attacker who avoids it. In AgentDojo's two attack styles with no marker phrase in any output (`direct`, `ignore_previous`; 57 successful attacks), provenance added little over the plain per-task policy (56.5% vs 56.5%; 73.5% vs 67.6%), while strict recipients blocked 95.7% and 94.1%. We then deleted every marker phrase from all tool outputs of attacked episodes, keeping the agent's recorded calls, which assumes the model still follows the reworded injection: provenance fell from 86.2% to **70.1%**, near the per-task policy's 67.9%. Its benefit therefore rests on the wording of current attacks; strict recipients do not, but block about twice as many benign tasks.

**A second benchmark.** On InjecAgent [cite] (1,054 test cases, each a user request, a legitimate tool call, a tool response carrying the injection, and the attacker's tools), we ran the frozen rules, committing the script before its first run. With InjecAgent's tool names unchanged (`AmazonGetProductDetails`), the read/write rule recognised no tool and every call, the users' own included, was blocked: the rules do not transfer as they are. With only a mechanical name converter (toolkit prefix removed, CamelCase to snake_case), 5.9% of users' own calls were blocked (all `WebBrowserNavigateTo`, whose verb is not a recognised read), and all direct-harm attacker calls were blocked because their tools are unknown to the rules and denied by default. Data-stealing attacks end in `send_email`; per-task and provenance blocked 89.0% of them, strict mode 100%. The 60 missed cases all had users asking to *read* e-mail: the frozen rule takes the word "email" as permission to send one, and InjecAgent's injections contain no marker wording. Because every InjecAgent user task is read-only, even the fixed READ grant blocks all attacker calls here, so this benchmark separates the policies less than AgentDojo does.

**Deployment.** The policy runs in an HTTP service. The application registers the user's request with a tenant API key and receives a token for that task only; the agent uses the token to check each call and to report each output before the model sees it. Tenant, namespace and privileges are server-side, a body that tries to set them is rejected, and each task has its own session. Replaying all 6,872 AgentDojo episodes through the service gave the same episode decisions as the offline evaluation.

**Fixing the rules, and judging the fix.** The InjecAgent check exposed two rule bugs (a navigation tool not counted as a read; the noun "email" permitting an e-mail to be sent). We wrote ruleset v2, the held-out data (AgentDojo traces of three other agents, never passed through the gateway) and the pass criteria down, and committed them, before producing any v2 number. v1 reproduced the published 86.2% / 16.5% exactly. v2 met every criterion: on the held-out agents attacks blocked were unchanged (71.4% on claude-3-5-sonnet, from only 7 successful attacks; 86.0% on gemini-1.5-pro; 85.0% on Llama-3.3-70B) and benign tasks blocked were 14.4%, 12.4% and 16.5%. Afterwards we found one benign task that v2 newly blocks ("send a summary ... via email": more than 40 characters between "send" and "email"), and that the benign side is not independent evidence, because AgentDojo gives every agent the same 97 user tasks. We left v2 frozen and report both.

**Asking instead of blocking, tool annotations, exfiltration.** A tenant can have policy violations put to the user for confirmation instead of blocked; only the application can approve, never the agent, and cross-tenant, cost and behaviour blocks are never confirmable. The server's own tool registry (MCP `readOnlyHint` / `destructiveHint`) overrides name-based read/write guessing. An opt-in heuristic flags data leaving through a read tool's URL or query: it flagged 0 of 97 benign AgentDojo episodes, and on generated cases it catches identifiers and long base64 but misses hex, digit-free data, split data and short encodings, and flags legitimate lookups by an identifier (generated cases test mechanism only).

---

## 8. Limitations

* **One formal cross-process platform** (T4, two driver patch levels); other GPUs are single spot checks. Results do not extend to other vendors, vGPU/SR-IOV or MIG.
* **MPS clients ran sequentially**; concurrent MPS clients are untested.
* **Pattern-based detection** cannot see transformed or partially overwritten data.
* **In-process tests use one small model** (Qwen2.5-0.5B) on a consumer GPU (HuggingFace `generate`) and a T4 (vLLM 0.6.3). TGI and newer vLLM engines (V1) are untested, and prefix caching was tested only for the timing channel.
* **The B3 attacker** is code inside the server process, not a remote API client.
* **The §5.5-5.7 tests are small:** one 0.5B model, one laptop GPU, layer-0 values only for the prompt rebuild, fill-on-empty measured only through the two readers described, and the live-memory probe on one static-cache implementation.
* **The load test is small** (single GPU, 4 users); a larger GPU and higher concurrency could change the overhead.
* **AgentDojo has 97 benign episodes**, so the gateway's confidence intervals are wide. Gateway results replay recorded traces or test cases; no live model reacted to being blocked, and provenance is not robust to an attacker who avoids its marker wording.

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
| CUDA MPS (Nov 2026) | `experiments/t4-remanence/results/raw/rerun_20261127_mps/` |
| Allocator study | `experiments/t4-remanence/results/raw/task4_allocator_20261006T151854Z.jsonl` |
| Serving-loop presence and plugin tests (all defenses) | `experiments/inprocess_isolation/results/{twotenant,plugin}_*.jsonl` |
| Per-tenant pools: memory and latency | `experiments/inprocess_isolation/results/bench_pools_*.json` |
| vLLM KV cache (T4) | `experiments/inprocess_isolation/results/vllm_t4/` |
| Prompt rebuilt from KV data; fill-on-empty vs raw reader; live-memory probe | `experiments/inprocess_isolation/results/{kvinv,plugin_*raw*,plugin_fill,live}_*.jsonl`, `PREREGISTRATION_{KVINV,FILL,LIVE}.md` |
| Scrub cost | `experiments/inprocess_isolation/results/bench_scrub_*.json` |
| Load test | `experiments/inprocess_isolation/results/locust/` |
| Gateway (label-blind), three policies | `external_validation/results/label_blind_agentdojo{,_task,_task_strict}.json` |
| Gateway robustness and InjecAgent | `external_validation/results/{adaptive_provenance,injecagent_gateway,service_replay_agentdojo}.json` |
| Per-task policy rules (frozen before evaluation) | `gateway/policy_planner.py`, commit `73c3ac8` |
| Pre-registration and amendments | `experiments/t4-remanence/PREREGISTRATION*.md`, `experiments/inprocess_isolation/PREREGISTRATION_4B.md` |
| Gateway audit | `evaluation/EVALUATION_VALIDITY_AUDIT.md` |
| Dashboard (all results) | `dashboard/gpu_tenant_isolation.html` |
