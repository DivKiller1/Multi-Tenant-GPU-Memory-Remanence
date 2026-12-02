# Threat Model: Multi-Tenant AI Inference on Shared GPUs

This document defines the trust boundaries the project studies, links each to prior work, and states the limits of the evidence.

## 1. Trust Boundaries

| # | Boundary | Who is on each side | Status from our measurements |
|---|---|---|---|
| B1 | **Process / container / pod teardown** on one GPU (time-slicing, no MIG) | Tenant A's process exits; Tenant B's process allocates afterwards | **Holds** on the tested stack. 0 bytes recovered in 480 valid cross-process trials (420 October + 60 November rerun); ≤ 3.3% upper bound over 90 guaranteed-overlap trials. Also with both processes running through CUDA MPS, one after the other (driver 595.112.07): 0 matches in 90 trials, ≤ 5.0% over 60 full-coverage trials |
| B2 | **Concurrent processes** on one GPU | A holds memory while B allocates all free VRAM | **Holds.** 30/30 trials, 0 matches (MMU isolation sanity check) |
| B3 | **Requests inside one process** (shared inference server) | Tenant A's request frees tensors; Tenant B's request allocates in the same process | **Does not hold at the allocator.** PyTorch's caching allocator reuses freed blocks unscrubbed (LR = 1.000) |
| B4 | **Inference-engine semantics** (KV-cache blocks, attention masks, prefix caching) | Tenant B's prompt processed by the same engine after Tenant A's | **Exposed to co-resident code, not to the API.** Plugin read of an uninitialised buffer recovered the prior prompt in 30/30 trials (also after `empty_cache()`); the next tenant's normal output was bit-identical in 90/90. TenantIsolation or per-tenant pools: 0/30. In vLLM's paged KV cache, part of the prior tenant's KV data survived the next request in 30/30 trials; zeroing freed blocks: 0/30. **Timing channel:** with vLLM's shared prefix cache, an ordinary API client identified another tenant's document from first-token latency in 30/30 trials; a per-tenant cache salt: 5/30 (chance) |
| B5 | **Agent ↔ tool** (MCP / function calling) | An LLM agent acting for a user; tools and the data they return, which may carry injected instructions | Gateway prototype evaluated; see §3 |

Tested stack for B1–B3: NVIDIA Tesla T4 (AWS g4dn.xlarge), driver **595.91.07**, Linux 6.8.0-1066-aws, CUDA runtime 12.4, persistence mode on. Pilot runs on driver 580.178.04 (T4) and 555.97 (RTX 2050, Windows WDDM) gave the same result.

## 2. GPU Memory Remanence

**Reference literature:** *LeftoverLocals* (CVE-2023-4969, Trail of Bits, 2024) showed that GPU local memory on Apple, AMD, Qualcomm and Imagination GPUs could be read by another process. NVIDIA stated its products were not affected.

**Attacker model (B1/B2):** an unprivileged co-tenant that can run CUDA code on the same physical GPU after (or while) the victim runs, and can allocate uninitialised device memory (`cuMemAlloc`, `torch.empty` with caching disabled).

**Result:** on the tested stack the driver hands cross-process allocations back zeroed, so this attacker recovers nothing. A scrubbing admission controller (the project's original plan) would therefore mitigate nothing measurable here, and it is not presented as a contribution. This says nothing about other vendors, older drivers, vGPU/SR-IOV, MIG, or GPUs we did not test.

**Attacker model (B3):** a tenant whose requests are served by the same process as the victim's. Examples include multi-tenant inference servers, notebook/kernel sharing, and plugin or tool code running inside the server.

**Result:** freed tensors keep their contents and are reused as the next allocation, so stale data is present. Reading it requires an uninitialised read inside the shared process (for example `torch.empty` without a write, a bug, or code running in the server). Normal generation did not expose it in our tests (B4); the shared vLLM prefix cache is a separate, API-level timing leak.

**Mitigations for B3 (implemented and measured in `experiments/inprocess_isolation/`):** scrub-on-tenant-switch (`TenantIsolation`), per-tenant allocator pools, and a freed-block scrub inside vLLM. A process per tenant also avoids the exposure on the tested stack.

**Further B3 results (28 Nov, 30 trials each, criteria committed first).** (a) Leaked freed KV values alone rebuild the prompt (secret recovered 30/30; control 0/30; TenantIsolation 0/30). (b) PyTorch's built-in fill-on-empty stops an attacker who reads through `torch.empty` (0/30) but not one who takes memory from the caching allocator directly (30/30); TenantIsolation stops both. (c) Tenant data also sits in memory that is still allocated: a static KV cache reset at the start of the next request leaves it live (30/30, TenantIsolation does not help); reset at the end of the request leaves none (0/30); the default dynamic cache leaves none (0/30). Not tested: other models and GPUs, CUDA graphs, library workspaces.

## 3. Agent Tool-Call Exploitation

**Reference literature:** InjecAgent (2024), AgentDojo (2024) on indirect prompt injection; CVE-2025-49596 (MCP Inspector RCE); scans finding roughly 38–41% of public MCP servers unauthenticated.

**Attacker model:** content an agent reads (tool outputs, documents, e-mails) carries instructions that make the agent misuse its legitimate tool permissions (a confused deputy).

**Gateway stance:** the gateway enforces identity, scope and privilege per call (AADV), a cost budget (PERAI), and an output scan (RVS).

**Measured effectiveness (label-blind, AgentDojo gpt-4o traces):** the gateway cannot detect whether an injection is present (ROC-AUC 0.515). It blocks 91% of *successful* attacks because they need a write-type tool call, but it also blocks 56% of benign tasks. RVS and PERAI never fired. In practice this is a read-only allowlist. That fixed grant is not a usable defense. Per-task tool policies with argument provenance block 86.2% of successful attacks at 16.5% of benign tasks on the same traces. Provenance relies on injections containing instruction-like wording: a simulated attacker who avoids that wording brings it down to 70.1%, close to the plain per-task policy (67.9%). Earlier numbers from evaluations that leaked labels are withdrawn; see `evaluation/EVALUATION_VALIDITY_AUDIT.md`.

## 4. Limitations

* **Hardware scope.** One formal platform (T4, driver 595.91.07). A100, RTX 4090 and RTX 2050 results are single spot-check runs. The early "RTX 3050" runs in `archive/PROGRESS_TRACKER.md` were recorded on the team's laptop, which `nvidia-smi` reports as an RTX 2050; that device label is unverified.
* **Statistical scope.** Fixed-size-probe configurations have ≈ 9.6% probability of zero overlap in 30 trials (Amendment 002 states 9.3%, an arithmetic slip), so they are weak evidence on their own. The ≤ 3.3% bound rests on the 90 all-free-VRAM trials.
* **Reruns.** `size_85pct_vram` and `alloc_fragmented` timed out in October; after the generator fix they were rerun in November on driver 595.112.07 (30/30 valid each, 0 matches) and are reported as a separate environment. The MPS study (November, driver 595.112.07, 90 trials, 0 matches) ran victim and probe one after the other under one user; reads between simultaneously live MPS clients and `-multiuser-server` mode are untested.
* **In-process scope.** The serving-loop test uses one small model (Qwen2.5-0.5B) on one consumer GPU (RTX 2050) with HuggingFace `generate`, plus vLLM 0.6.3 on a Tesla T4. TGI and newer vLLM engines are untested. The vLLM scrub is tested both when idle and as a block-manager hook under concurrent batching. The attacker is code inside the server process, not a remote API client.
* **Pattern-based detection.** The scanner looks for a known 64-byte pattern. It cannot detect transformed or partially overwritten data, and it does not try to reconstruct real prompts or weights.
* **Task 4A scope.** Task 4A tests the PyTorch caching allocator directly, not a serving engine.
* **Gateway evaluation.** The synthetic 1,500-case set is a conformance test only. AgentDojo has 97 benign episodes (wide confidence intervals) and no tenant concept, so scope/identity checks are untested there.
* **Gateway rules.** Ruleset v2 fixed two bugs found on InjecAgent and passed criteria fixed beforehand, but newly blocks one benign AgentDojo task and the benign tasks are the same for every agent. The exfiltration check is a heuristic: it misses hex, digit-free, split and short encodings.
* **Gateway service.** Identity and privileges are server-side and sessions are per task (`gateway/service.py`), but sessions live in memory (lost on restart) and the agent is trusted to report tool outputs before showing them to the model.
* **Security boundary.** The host, driver, orchestrator and gateway are assumed uncompromised. Hypervisor or root compromise is out of scope.

## 5. Non-Goals

* Side channels (cache timing, MIG L2 interference), Rowhammer-class attacks (GPUHammer), compression side channels (GPU.zip).
* Confidential-computing / TEE deployments.
* Persistent-state attacks through databases or vector stores.
