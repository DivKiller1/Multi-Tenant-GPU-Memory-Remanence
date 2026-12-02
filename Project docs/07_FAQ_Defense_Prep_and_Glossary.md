# FAQ, Defense Preparation, and Glossary

> **Purpose of this document:** Plain-language definitions of every technical term in the project, and prepared answers to questions evaluators are likely to ask. Self-contained.

---

## 1. Project Context

A measurement study of where GPU memory isolation between AI-inference tenants holds (across processes) and where it breaks (inside a shared process), plus an honestly evaluated tool-call gateway for AI agents. See `01_Project_Master_Overview.md`.

---

## 2. Glossary

| Term | Definition |
|---|---|
| **Multi-tenant inference** | Several customers' AI workloads running on the same hardware to save cost. |
| **GPU time-slicing** | Sharing a GPU by letting processes take turns. There is no hardware memory partition, but each process has its own GPU address space. |
| **NVIDIA MIG (Multi-Instance GPU)** | Hardware partitioning of one GPU into up to 7 isolated instances. Only on datacenter GPUs (A100/H100/H200-class), not T4/A10G/L4. |
| **VRAM remanence** | Data that remains in GPU memory after its owner frees it and can be read by the next user of that memory. |
| **`cudaMalloc()` / `cuMemAlloc`** | CUDA calls that allocate GPU memory. They are documented not to zero memory, but the driver can still hand a *new process* pages that were zeroed when the previous process released them. |
| **`cudaMemset()`** | CUDA call that fills memory, for example with zeros. Used here for the negative control and as a candidate in-process mitigation (zero-on-free). |
| **Caching allocator** | A framework-level memory pool (for example PyTorch's) that keeps freed GPU blocks and reuses them for later requests in the same process, without returning them to the driver and without clearing them. |
| **KV cache** | The attention keys/values an LLM keeps for the tokens of a conversation; derived from the user's prompt and the model's response. |
| **Process boundary** | The separation between OS processes. On the tested stack, GPU memory does not leak across it. |
| **Pattern block** | 64-byte marker written by the victim: `nonce | trial_id | position | nonce | SHA-256 prefix`. Unique per trial and per position. |
| **LR (Lexical Recovery)** | Fraction of scanned bytes that are exact copies of the victim's pattern blocks. 0 = nothing recovered; 1 = fully recovered. |
| **Fixed-size vs all-free probe** | A fixed-size probe allocates as much as the victim did, and may miss the victim's old pages. An all-free probe allocates nearly all free VRAM, which guarantees overlap. |
| **Rule of Three** | With 0 events in *n* independent trials, the 95% upper bound on the event probability is ≈ 3/*n*. With *n* = 90 this gives 3.3%. |
| **Wilson interval** | A confidence interval for a proportion that behaves well near 0 and 1. |
| **Pre-registration / amendment** | Hypotheses, verdict rules and thresholds written down before data collection; any later change is a numbered, dated amendment. |
| **NO_LEAK_OBSERVED** | Pre-registered verdict: zero exact pattern matches with controls passing, scoped to the tested hardware/driver. "Weak evidence" when the probe was fixed-size. |
| **INCONCLUSIVE** | Pre-registered verdict when a configuration could not produce valid trials (here: 300 s timeouts). |
| **MPS (Multi-Process Service)** | NVIDIA service that lets processes run on one GPU concurrently through a shared server; from Volta onwards each client keeps its own address space. Our rerun: 90 trials, 0 matches (sequential clients). |
| **MCP (Model Context Protocol)** | A protocol that lets AI agents call external tools. |
| **Prompt injection (indirect)** | Instructions hidden in content the agent reads (for example a tool result) that make it act against the user. |
| **Confused deputy** | A trusted component (the agent) tricked into misusing its own legitimate permissions. |
| **AADV** | Agent Authorization Divergence Vector: 6 per-call checks (scope, privilege, identity, sequence, persistence, resource). |
| **CDDI** | In the gateway: weighted sum of AADV, forced to 1.0 on a hard scope/privilege/identity violation. In `experiments/real_workload/`: a separate timing statistic over an LLM serving session. |
| **PERAI** | Pre-execution cost estimate per tool call, with per-call and session limits. |
| **RVS** | Output scan: 0.6 × similarity to a sensitive corpus + 0.4 × sensitive-regex coverage; QUARANTINE at ≥ 0.30. |
| **CPSI** | Earlier combined score max(CDDI, RVS, PERAI, LR_hardware). Retained in code, no longer a claimed contribution (LR_hardware is 0 on the tested stack). |
| **Label leakage** | When information about the ground-truth label reaches the detector's input, so the evaluation measures the label rather than the detector. |
| **Label-blind evaluation** | Detector inputs are built only from data a real deployment would see; checked with a label-permutation test (AUC ≈ 0.5). |
| **ROC-AUC** | Probability that a random positive scores higher than a random negative. 0.5 = chance, 1.0 = perfect. |
| **AgentDojo** | Public benchmark of agent tasks with injected tool outputs; records whether each injection succeeded. |

---

## 3. Frequently Asked Questions

### Findings

**Q: What is the main result, in one sentence?**
A: On a Tesla T4 with driver 595.91.07, GPU memory does not leak between processes (0 of 480 valid cross-process trials; ≤ 3.3% bound), but it leaks completely between requests inside one process, because PyTorch's caching allocator reuses freed memory without clearing it.

**Q: Your original plan was to build a scrubber. Didn't the project fail?**
A: The hypothesis was falsified, and that is a result. A pre-registered experiment designed so that a negative outcome is publishable showed the driver already isolates processes. Building a scrubber for a leak we could not observe would have been indefensible ("what attack does it stop that the driver does not?"). We therefore reported where the boundary actually is. The in-process finding is what matters for modern inference servers, which put many users in one process.

**Q: How do you know the probe would have found data if it were there?**
A: Three controls. (1) `validate_scanner.py` before and after the matrix recovers 100% of a pattern buffer, finds a 1% planted pattern and reports 0 false positives on a zeroed buffer. (2) The `same_process_reuse` control in the same run recovered LR = 1.000 in 30/30 trials. (3) Task 4A recovered 100% through PyTorch's allocator. The scanner works; the driver zeroes across processes.

**Q: "0 of 480" sounds strong. Is it?**
A: Not all 480 trials are equal. A 1 GiB probe on ~13.3 GiB of free memory only lands on the victim's old pages about 7.5% of the time, so a fixed-size configuration with 0/30 has about a 9.6% chance of never having looked in the right place (Amendment 002 states 9.3%, an arithmetic slip). We label those *weak evidence* (Amendment 002). The quantitative bound comes from the 90 trials whose probe took all free VRAM: 0/90 gives ≤ 3.3% at 95% confidence.

**Q: Does this mean NVIDIA GPUs are safe?**
A: No. It means that on this GPU, driver, kernel and configuration, the driver isolates processes. Other drivers, vGPU/SR-IOV setups, MIG, other vendors (LeftoverLocals affected Apple/AMD/Qualcomm/Imagination) and in-process sharing are different questions. A100, RTX 4090 and RTX 2050 agreed in single spot-check runs only.

**Q: Why did two configurations time out, and are they a problem?**
A: The pattern generator built the buffer 64 bytes at a time in Python (~32 s per GiB), so the 11.3 GiB configuration needed ~365 s against a 300 s limit. The fragmented configuration regenerated the pattern from the start for every fragment. Amendment 003 replaces the generator with a vectorised version, shown to be byte-identical by `test_pattern_fastpath.py` and ~25× faster. Rerun on a T4 in November (driver 595.112.07), both have 30/30 valid trials and 0 matches. They do not affect the ≤ 3.3% bound, which comes from the all-free-VRAM configurations.

### In-process leak

**Q: Is the in-process leak an actual attack?**
A: It shows the data is *present*: the next tenant's tensor literally contains the previous tenant's bytes until overwritten. Exploiting it needs an uninitialised read in the shared process (for example `torch.empty` without a write, a bug, or attacker code in a plugin or tool running inside the server). In our serving-loop test (Task 4B), such a read recovered the prior tenant's prompt as plain text in 30/30 trials, while a normal API request for the next tenant was unaffected. So the exposure is to code inside the server, not to ordinary API users.

**Q: Did you test vLLM?**
A: Yes, vLLM 0.6.3 on a Tesla T4. Part of the previous tenant's KV data (32% of its blocks) survived the next tenant's request in 30/30 trials; zeroing freed blocks gave 0/30 at about 1% throughput cost. Under concurrent batching, a hook in the block manager cut stale values from about 58% to the 0.5% noise floor. Its shared prefix cache also leaked through timing (30/30), and a per-tenant cache salt reduced that to chance (5/30). Newer vLLM versions and TGI are untested.

**Q: How would you fix the in-process leak?**
A: We built two fixes. Scrubbing freed memory on each tenant switch (`TenantIsolation`) gave 0/30 leaks at about 1.4 ms per request. Per-tenant allocator pools also gave 0 leaks without per-request zeroing, at a memory cost (+26 MiB per active tenant against a flat 6 MiB with scrubbing). PyTorch's fill-on-empty stops a `torch.empty` reader but not one that reads the allocator directly. One process per tenant is the strongest option. Scrubbing freed memory does not cover memory that is still allocated: a static KV cache must be reset at the end of each request.

### Agent gateway

**Q: What does the gateway do?**
A: Before each tool call it checks the agent's identity, namespace and privilege (hard block on violation), scores behavioural signals (CDDI), estimates cost (PERAI), and scans the tool's output for sensitive data (RVS).

**Q: Earlier slides showed ROC-AUC 1.0 on AgentDojo. What happened?**
A: Our own audit found that the evaluation script set the call's required privilege to WRITE for attack episodes and READ for benign ones, so the label decided the outcome. We removed the leak and re-ran from the agent traces alone. The gateway scores 0.515 (chance) at telling injected from clean episodes. It blocks 91% of *successful* attacks, but it also blocks 56% of benign tasks, because its only active signal is "the agent used a write-type tool". RVS and PERAI never fired. The old numbers are withdrawn; see `evaluation/EVALUATION_VALIDITY_AUDIT.md`.

**Q: And the internal 0.8741 and the 58 unique preventions?**
A: The synthetic attacks were built by flipping exactly the fields the gateway checks, and the tenant-transition scores were assigned from the labels. Those numbers measure the generator, not detection. The synthetic set remains useful as a conformance test (does the gateway enforce its rules?).

**Q: So is the gateway useless?**
A: As a detector of injection, yes, in its current form. As a policy enforcer it does what it is told; the problem is that "this agent may only read" is the wrong policy for agents that legitimately write. We then built a per-task tool policy (which tools and arguments this user request justifies) with argument provenance: 86.2% of successful attacks blocked at 16.5% of benign tasks, falling to 70.1% against a simulated adaptive attacker. This direction is consistent with newer defenses in the literature.

**Q: Is anything about the gateway still valid?**
A: Yes: its rule conformance (10/10 policy cases), its overhead (0.0860 ms mean, 0.4494 ms P99, single client), and the timing-based CDDI on real vLLM traffic (FPR 1.53%; detects sweep probing at 42.5–77.5% TPR but not burst or oracle patterns).

### Novelty & prior art

**Q: What is actually new?**
A: A pre-registered, statistically bounded measurement that places the GPU memory isolation boundary for multi-tenant inference at the *process*, with the overlap problem of fixed-size probes treated explicitly, contrasted with complete leakage through a framework allocator inside one process. Plus an audited, label-blind evaluation of a policy-based agent gateway that documents a negative result.

**Q: Isn't LeftoverLocals the same thing?**
A: No. LeftoverLocals (CVE-2023-4969) read on-chip *local* memory on Apple, AMD, Qualcomm and Imagination GPUs; NVIDIA stated it was unaffected. We test *device memory* reuse on NVIDIA, across and within processes.

**Q: Isn't NVIDIAScape (CVE-2025-23266) evidence for your premise?**
A: It is a container-escape bug in the NVIDIA Container Toolkit, not a memory leak. We cite it only as context that GPU-host boundaries can fail; a host escape is outside our threat model.

### Methodology & limitations

**Q: Why should we trust numbers that were revised after the fact?**
A: Every revision is recorded and traceable rather than silent. Verdict rules were fixed before the data (PREREGISTRATION.md, 2026-10-03); changes are numbered amendments; raw logs are immutable; and the gateway audit lists each withdrawn number with its cause. The revisions all made claims weaker, not stronger.

**Q: What are the biggest limitations?**
A: One formal hardware platform; one small model and one consumer GPU for the in-process serving-loop test; vLLM tested only at version 0.6.3 and TGI not at all; the in-process attacker must already run code inside the server; the cross-process scanner matches a known pattern (cannot see transformed data); 97 benign AgentDojo episodes (wide intervals); no live model behind the gateway. Full list: `THREAT_MODEL.md` §4.

**Q: Is publishing exploit code a risk?**
A: All experiments ran on the team's own instances and laptop. The harness writes and reads its own random pattern; it does not target other users or systems.

### Team & process

**Q: Who did what?**
A: Infrastructure (AWS testbed, cost control), GPU security (harness, matrix, allocator study, amendments), agent security (gateway), evaluation and documentation (statistics, real-workload evaluation, audit, docs). See `05_Team_Roles_and_Responsibilities.md`.

**Q: With unlimited budget, what next?**
A: Repeat the matrix across driver versions and GPUs (A10G, L4, H100 with and without MIG, vGPU) at n ≥ 30; test newer vLLM engines and TGI, and repeat the in-process tests with larger models; run MPS with both clients alive; package the fixes as a library; evaluate the gateway with a live model and an attacker that rewrites its injections.

---

## 4. Key Facts Reference

### Formal experiment (Tesla T4)
- AWS g4dn.xlarge, `ap-south-1`; Tesla T4 15,360 MiB; driver **595.91.07**; CUDA runtime 12.4; Linux 6.8.0-1066-aws; 2026-10-05/06. Instance terminated.
- 510 scheduled trials, 17 configurations × 30; **450 valid = 420 cross-process + 30 intra-process control**; 60 invalid (timeouts), rerun in November and all valid: 480 valid cross-process trials in total.
- Cross-process exact matches: **0**. Guaranteed-overlap pooled n = 90: **≤ 3.3%** (Wilson [0, 0.040]).
- Intra-process control: LR = 1.000 (16,777,216 blocks per 1 GiB trial).
- Task 4A (PyTorch caching allocator): 150/150 reuse trials LR = 1.000; 30/30 larger-request trials LR = 0.
- MPS (Nov 2026, driver 595.112.07): 90/90 valid, 0 matches; 0/60 full-coverage (≤ 5.0%). Clients ran one after another. The October attempt (5 trials) was withdrawn.
- Nov 2026 rerun (driver 595.112.07): `size_85pct_vram` (12.29 GiB) and `alloc_fragmented`, 30/30 valid each, 0 matches.

### Gateway robustness
- Simulated attacker avoiding provenance's marker wording: 86.2% → 70.1% blocked (per-task alone 67.9%).
- InjecAgent, rules unchanged, tool names converted: attacker calls blocked 94.3% (strict 100%); users' own calls blocked 5.9%.
- HTTP service reproduces the AgentDojo result in all 6,872 episodes.

### In-process serving loop (RTX 2050, Qwen2.5-0.5B)
- Co-resident plugin read prior tenant's prompt as text: **30/30**, also after `empty_cache()`; control 0/30.
- With TenantIsolation: **0/30** in all four tests; tenant B output bit-identical.
- Cost: ~1.1–1.4 ms per request (0.006–0.08% of request time); load test 1.31 ± 0.05 vs 1.35 ± 0.05 req/s (no measurable change).
- Pilot (2026-10-04, driver 580.178.04): superseded.

### Other hardware (spot checks, not n = 30)
- A100 PCIe-40GB (driver 595.71.05), 2 runs; RTX 4090, 1 run; RTX 2050 local pilot (driver 555.97): LR = 0 cross-process.

### Gateway
- AgentDojo label-blind (gpt-4o traces, commit 089ed468; 97 benign, 6,775 attacked, 1,936 successful): ROC-AUC **0.515** (injection present), **0.676** (injection succeeded); blocks 91.3% of successful attacks at **55.7%** benign block rate.
- Real-workload timing CDDI (vLLM, RTX 4090): FPR 1.53% at τ = 1.1253; sweep TPR 42.5% (5 q) / 77.5% (10 q); burst/oracle 0%; Zephyr-7B 196 sessions FPR 0%.
- Overhead: mean 0.0860 ms, P99 0.4494 ms per call (single client).
- **Withdrawn:** internal ROC-AUC 0.8741; AgentDojo ROC-AUC 1.0 / recall 100%; InjecAgent recall 1.0; 58 unique cross-plane preventions; PERAI "95.03% accuracy" as a general figure (12 hand-written calls).

### CVEs and context
- CVE-2025-23266 "NVIDIAScape": NVIDIA Container Toolkit escape, CVSS 9.0 (Wiz Research, July 2025). Context only.
- CVE-2025-49596: MCP Inspector RCE, CVSS 9.4 (Oligo Security).
- ~38–41% of scanned public MCP servers unauthenticated (2026 scans).
- LeftoverLocals CVE-2023-4969: Apple/AMD/Qualcomm/Imagination; NVIDIA not affected.
