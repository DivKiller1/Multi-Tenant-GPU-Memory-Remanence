# Research, Prior Art, and Novelty Justification

> **Purpose of this document:** A complete literature review of everything this project builds on, references, or distinguishes itself from — including every vulnerability (CVE), academic paper, and industry framework referenced anywhere in this project's development. Self-contained.

---

## 1. Project Context (brief recap)

This project measures where GPU memory isolation between AI-inference tenants holds and where it breaks (primary contribution), and evaluates a gateway for AI-agent tool calls (secondary). See `01_Project_Master_Overview.md` for full background.

---

## 2. GPU / Hardware Layer — Prior Art

### 2.1 The foundational technical fact and our empirical findings

NVIDIA's own CUDA documentation confirms that `cudaMalloc()` does not clear/zero memory upon allocation. This is a long-documented, intentional performance tradeoff, not a secret or a bug.

"Not zeroed on allocation" does not by itself mean "readable by another tenant". Our pre-registered study (`experiments/t4-remanence/REPORT.md`; Tesla T4, driver 595.91.07) separates the two:
1. **Across processes the boundary holds.** 0 exact pattern matches in 480 valid cross-process trials (clean exit, SIGKILL, context leak, delays, sizes, two back-ends, concurrent victim). Over the 90 guaranteed-overlap trials the leak probability is ≤ 3.3% (95%). The driver returns zeroed pages to a new process.
2. **Inside a process the boundary does not exist.** Raw CUDA reuse (`same_process_reuse`) and PyTorch's caching allocator both return the previous owner's data intact (LR = 1.000; 150/150 two-tenant reuse trials).
3. **Implication:** the meaningful perimeter is the process. Multi-tenant inference servers that serve many users from one process (vLLM, TGI, Triton and similar) are inside it. We tested two serving paths. In a HuggingFace serving loop, code inside the server process read the previous tenant's prompt (30/30). In vLLM 0.6.3, part of the previous tenant's KV data survived the next tenant's request (30/30), and a shared prefix cache leaked which document another tenant used through timing (30/30). Reading another user's data through an ordinary vLLM API request was not shown; the timing channel is the one remote-client result. TGI, Triton and newer vLLM engines are untested.

### 2.2 CVE-2025-23266 — "NVIDIAScape"
- **What it is:** A critical container-escape vulnerability in the NVIDIA Container Toolkit.
- **Severity:** CVSS 9.0 out of 10.
- **Discovered by:** Wiz Research (Public disclosure July 17, 2025).
- **Why it matters here:** It shows that the container boundary on GPU hosts can be broken (no credentials, roughly three lines in a crafted image). It is a container-runtime escape, **not** a GPU-memory leak; we cite it as context on GPU-host trust boundaries, not as evidence for remanence. An attacker who escapes to the host is outside our threat model (see `THREAT_MODEL.md`).

### 2.3 LeftoverLocals — CVE-2023-4969 (important distinction)
- **What it is:** A vulnerability allowing a process to read data left behind by a previous process in a GPU's fast on-chip "local memory."
- **Discovered by:** Trail of Bits (Tyler Sorensen and Heidy Khlaaf), with a proof-of-concept (`PoCLLMAttack`) demonstrating eavesdropping on another user's interactive LLM session.
- **Critical caveat — read carefully:** This vulnerability affects GPUs from **Apple, AMD, Qualcomm, and Imagination**. **NVIDIA and Intel have confirmed their products are NOT affected** by this specific vulnerability.
- **How this project cites it:** As background showing that cross-process GPU memory leakage is a real attack class on some vendors' hardware. Our target hardware (NVIDIA T4) is confirmed unaffected by LeftoverLocals specifically. We tested the related question for device memory (global VRAM) on NVIDIA, and found no cross-process leak on the tested stack.

### 2.4 NVIDIA Multi-Instance GPU (MIG) — the existing hardware fix, and its limits
- **What it is:** NVIDIA's hardware-level GPU partitioning feature, available on Ampere-architecture-and-newer datacenter GPUs. It divides one physical GPU into up to **seven fully isolated instances**, each with its own dedicated memory, cache, and compute cores — providing a true hardware-enforced isolation boundary.
- **Relevance:** MIG is only available on datacenter-class GPUs (A100, H100, H200-class). It is **not available** on the T4, A10G or L4, which budget deployments (and our testbed) use. Those deployments share GPUs by time-slicing or by serving tenants from one process, which are the two boundaries we measured. MIG would not help the in-process case either, since all tenants of one server process sit in the same MIG instance.

### 2.5 "Behind Bars" (USENIX Security 2026) — even MIG isn't fully airtight
- **What it found:** Despite MIG's hardware partitioning design, cross-instance L2 cache interference can still occur via memory barriers, meaning memory barriers generated in one MIG instance can have side effects that propagate across instances.
- **Relevance:** Cited as context showing that even the "gold standard" hardware isolation option has open research problems — but this project does **not** target or reproduce this specific MIG-cache side channel, since it is PhD-level side-channel reverse-engineering work, outside this project's two-semester undergraduate scope.

### 2.6 Other related 2026 academic work (cited as context, not directly reproduced)
- **"GHost in the Shell" (IEEE S&P 2026):** A GPU-to-host memory attack, with a proposed mitigation using a zeroized tracking table that initializes new memory regions with zeroized entries and validates access against a whitelist. Targets host-GPU shared memory specifically, which is a different mechanism from the tenant-to-tenant VRAM remanence this project targets.
- **"CloakLM" (2026):** Targets hardware without confidential-computing support. It fragments and permutes the physical layout of model weights in GPU memory so that raw memory captures yield incoherent data. It is related in spirit (protecting data in GPU memory on commodity hardware), but it is a defense, while our work is a measurement of where protection is needed.
- **GPUHammer / GPUBreach:** Rowhammer-class attacks on GPU memory (inducing bit-flips via repeated memory access) — a different attack vector (data corruption, not data leakage) from what this project targets, included for completeness in the literature review.
- **GPU.zip:** A side-channel attack exploiting graphical data compression to leak visual data from other processes — another related-but-distinct attack class.

### 2.7 Confidential Computing (an alternative, heavier-weight solution)
- **What it is:** Running model-serving containers inside a hardware-based Trusted Execution Environment (TEE) — e.g., Confidential Containers (CoCo) — so that both the model and data-in-use are encrypted and protected even from a compromised host OS or hypervisor.
- **Why this project doesn't pursue it:** Like MIG, it needs specific hardware/platform support. It also isolates the serving process from the host, not one tenant's requests from another's inside that process.

---

## 3. Agent / MCP Layer — Prior Art

### 3.1 The MCP specification's authentication gap
The official MCP specification leaves authentication implementation substantially up to individual server developers, particularly for local/stdio-based transport. OAuth 2.1 support was added to the specification for remote HTTP-based servers, but real-world adoption of these mechanisms has been inconsistent — this is an **adoption gap as much as a specification gap**.

### 3.2 CVE-2025-49596 — MCP Inspector RCE
- **What it is:** A Remote Code Execution and DNS rebinding vulnerability in the MCP Inspector project.
- **Severity:** CVSS 9.4 (Critical).
- **Discovered by:** Oligo Security Research, reported to Anthropic.
- **Why it matters:** If an attacker is on the same network as a machine hosting the proxy, or the proxy is exposed publicly, they can achieve direct command injection and remote code execution with the proxy's user privileges — a serious, high-severity real-world example of MCP tooling security gaps.

### 3.3 Large-scale server scans confirming the authentication gap
Multiple independent 2026 security scans converge on a consistent finding:
- A scan of 535 production MCP endpoints found **38%** have no authentication at the protocol level.
- A formal measurement study of 7,973 validated remote MCP servers found **40.55%** expose tool interfaces with zero authentication.

### 3.4 OWASP MCP Top 10
Industry risk-documentation frameworks (such as the OWASP MCP Top 10) catalog risks including tool poisoning, unauthenticated inspector endpoints, and dynamic capability escalation — confirming this is a recognized, cataloged risk category industry-wide, not a novel discovery by this project.

### 3.5 Existing agent-security/guardrail frameworks (why this project's agent layer is NOT claimed as novel)
Several named, published frameworks already address runtime enforcement for AI agents:
- **NeMo Guardrails** — general-purpose runtime guardrail framework.
- **MI9** — provides telemetry, continuous authorization, and containment for agentic systems.
- **AgentSpec** — customizable runtime enforcement using declarative policy specifications.
- **Aegis** — mediates model outputs through a trusted decision layer.
- **TrustAgent, CAAF, RAIL Guard** — various approaches to runtime constraint enforcement, some explicitly extending Constitutional-AI-style critique/revise patterns to inference time rather than training time.

**Framing:** Because this space already has several mature frameworks, the project's gateway is its **secondary contribution**, built from established patterns (interception proxy, RBAC, anomaly scores) and not claimed as novel. Its value to the project is an honest, label-blind evaluation that shows the limits of fixed privilege rules.

### 3.6 Agent-security benchmarks used
- **AgentDojo** (ETH Zürich SPY Lab): suites of realistic agent tasks (banking, Slack, travel, workspace) with injected tool outputs. Each run records whether the injection goal was achieved (`security`). We use its published gpt-4o traces at commit `089ed468`.
- **InjecAgent:** injection test cases for tool-using agents. It contains attack cases only, so a detector's false-positive rate and ROC-AUC cannot be measured on it alone. Earlier results on it are withdrawn (see `evaluation/EVALUATION_VALIDITY_AUDIT.md`). A later run with the rules unchanged (method fixed beforehand) is reported in `gateway/README.md`.

---

## 4. The Precise Contribution

**Not claimed as novel:**
- That `cudaMalloc()` does not zero memory (documented by NVIDIA), or that cross-process GPU leaks exist on some hardware (LeftoverLocals).
- MCP authentication gaps (OWASP, CVEs, server scans).
- The architecture of an agent-authorization gateway (NeMo Guardrails, MI9, AgentSpec and others).
- Any universal statement about remanence across all GPUs, drivers or vendors.

**Claimed:**

1. **A pre-registered measurement of the GPU memory isolation boundary for multi-tenant inference on commodity, non-MIG hardware.** On a Tesla T4 (driver 595.91.07) we bound cross-process leakage at ≤ 3.3% (0 of 90 guaranteed-overlap trials; 0 of 480 overall) with controls and amendments recorded. We show by contrast that a framework allocator inside one process returns 100% of one tenant's freed data to the next (150/150). The contribution is locating the boundary (process, not pod or GPU) together with the statistical treatment of probe overlap (fixed-size probes are weak evidence; only full-VRAM probes bound the rate).

2. **Redirecting the mitigation target.** The project's own original premise (scrub VRAM on pod exit) is a mitigation without a measurable threat on the tested stack. The measurable exposure is inside shared serving processes, where allocator caches must be tenant-scoped or scrubbed. We identify this target and build and measure mitigations for it: scrub on tenant switch (`TenantIsolation`: 0/30 leaks, ~1.4 ms per request), per-tenant allocator pools, a block-manager scrub hook for vLLM, and a per-tenant salt for vLLM's prefix cache. Clearing memory is a known technique; the claim is the measurement of where it is needed, what it costs, and where it does not help (a static KV cache keeps data in live memory).

3. **An audited, label-blind evaluation of a policy-based agent gateway.** We document how earlier evaluations leaked labels (synthetic attacks built from the detector's own rules; a privilege field set from the label) and report the corrected AgentDojo result: no detection of injection presence (ROC-AUC 0.515); 91% of successful attacks blocked at a 56% benign block rate. This negative result led to a per-task tool policy with argument provenance (86.2% / 16.5%; 70.1% blocked against a simulated adaptive attacker). A second rule version met criteria fixed beforehand on traces from three other agents (`gateway/README.md`).

---

## 5. Publication Pathways (honest assessment)

- **Achieved:** capstone report, replication package (raw logs, pre-registration and amendments, analysis and test scripts).
- **Realistic target:** an arXiv preprint and a workshop or student-track submission. The strongest framing is a short measurement paper on the process boundary, supported by the serving-loop and vLLM results (draft: `paper/draft.md`).
- **What reviewers will ask:** a single formal cross-process platform (T4), one small model in the serving-loop test, an older vLLM version, an in-process attacker that must already run code inside the server, and a gateway evaluated on replayed traces rather than a live model. See `THREAT_MODEL.md` §4.
