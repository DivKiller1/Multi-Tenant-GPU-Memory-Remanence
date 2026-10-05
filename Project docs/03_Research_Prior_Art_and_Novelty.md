# Research, Prior Art, and Novelty Justification

> **Purpose of this document:** A complete literature review of everything this project builds on, references, or distinguishes itself from — including every vulnerability (CVE), academic paper, and industry framework referenced anywhere in this project's development. Self-contained.

---

## 1. Project Context (brief recap)

This project defends shared ("multi-tenant") AI inference infrastructure at two layers: GPU hardware memory and AI-agent tool-call authorization. See `01_Project_Master_Overview.md` for full background.

---

## 2. GPU / Hardware Layer — Prior Art

### 2.1 The foundational technical fact and our empirical findings

NVIDIA's own CUDA documentation confirms that `cudaMalloc()` does not clear/zero memory upon allocation. This is a long-documented, intentional performance tradeoff, not a secret or a bug.

Our pre-registered experiments (`experiments/t4-remanence/COMPREHENSIVE_EXPERIMENT_RESULTS.md`) on AWS Tesla T4 (Driver 580.178.04) and local GPUs validated this nuanced reality:
1. **Intra-Process Memory Preservation:** Within the same CUDA context (`same_process_reuse`), allocating, freeing via `cuMemFree`, and reallocating memory retains **100% of previous data ($LR = 1.000000$)**. The CUDA runtime does not scrub memory between intra-process allocations.
2. **Cross-Process Driver Sanitization:** In contrast, across OS process boundaries (clean exit, `SIGKILL`, or concurrent execution), the patched NVIDIA driver kernel module zeroes physical pages before reallocating them ($LR = 0.000000$, `NO_LEAK_OBSERVED`).
3. **Implication:** VRAM remanence is **hardware- and driver-conditional**. Because heterogeneous multi-tenant cloud environments cannot guarantee driver patch compliance across all nodes, software-level admission verification remains essential.

### 2.2 CVE-2025-23266 — "NVIDIAScape"
- **What it is:** A critical container-escape vulnerability in the NVIDIA Container Toolkit.
- **Severity:** CVSS 9.0 out of 10.
- **Discovered by:** Wiz Research.
- **Why it matters here:** It demonstrates, in a real, disclosed vulnerability, that the isolation boundary between containers/tenants sharing a GPU can be broken — requiring no credentials, no kernel bugs, and exploitable with roughly three lines of code in a crafted container image. This directly supports the premise that GPU-shared infrastructure's trust boundaries are not as solid as commonly assumed.

### 2.3 LeftoverLocals — CVE-2023-4969 (important distinction)
- **What it is:** A vulnerability allowing a process to read data left behind by a previous process in a GPU's fast on-chip "local memory."
- **Discovered by:** Trail of Bits, with a proof-of-concept (`PoCLLMAttack`) demonstrating eavesdropping on another user's interactive LLM session.
- **Critical caveat — read carefully:** This vulnerability affects GPUs from **Apple, AMD, Qualcomm, and Imagination**. **NVIDIA and Intel have confirmed their products are NOT affected** by this specific vulnerability.
- **How this project cites it:** As **related conceptual background** — it establishes that the general concept of "GPU memory-leak-between-processes" is a real, demonstrated attack class in the industry — but it is explicitly **not** the mechanism this project reproduces, since our target hardware (NVIDIA T4) is confirmed unaffected by LeftoverLocals specifically. The mechanism this project targets instead is the separate, NVIDIA-relevant `cudaMalloc()` non-zeroing behavior described above.

### 2.4 NVIDIA Multi-Instance GPU (MIG) — the existing hardware fix, and its limits
- **What it is:** NVIDIA's hardware-level GPU partitioning feature, available on Ampere-architecture-and-newer datacenter GPUs. It divides one physical GPU into up to **seven fully isolated instances**, each with its own dedicated memory, cache, and compute cores — providing a true hardware-enforced isolation boundary.
- **The limitation this project exploits as its "gap":** MIG is only available on expensive datacenter-class GPUs (A100, H100, H200-class hardware). It is **not available** on cheaper, widely-deployed GPUs such as the NVIDIA T4, A10G, or L4 — the hardware most budget-conscious real-world deployments (including this project's own AWS testbed) actually use.

### 2.5 "Behind Bars" (USENIX Security 2026) — even MIG isn't fully airtight
- **What it found:** Despite MIG's hardware partitioning design, cross-instance L2 cache interference can still occur via memory barriers, meaning memory barriers generated in one MIG instance can have side effects that propagate across instances.
- **Relevance:** Cited as context showing that even the "gold standard" hardware isolation option has open research problems — but this project does **not** target or reproduce this specific MIG-cache side channel, since it is PhD-level side-channel reverse-engineering work, outside this project's two-semester undergraduate scope.

### 2.6 Other related 2026 academic work (cited as context, not directly reproduced)
- **"GHost in the Shell" (IEEE S&P 2026):** A GPU-to-host memory attack, with a proposed mitigation using a zeroized tracking table that initializes new memory regions with zeroized entries and validates access against a whitelist. Targets host-GPU shared memory specifically, which is a different mechanism from the tenant-to-tenant VRAM remanence this project targets.
- **"CloakLM" (2026):** Targets hardware without confidential-computing support — fragments and permutes the physical layout of model weights in GPU memory so that raw memory captures yield structurally incoherent data. This is the closest prior work in spirit (defending non-confidential-computing hardware), though it uses a different technique (layout obfuscation vs. this project's memory-zeroing approach).
- **GPUHammer / GPUBreach:** Rowhammer-class attacks on GPU memory (inducing bit-flips via repeated memory access) — a different attack vector (data corruption, not data leakage) from what this project targets, included for completeness in the literature review.
- **GPU.zip:** A side-channel attack exploiting graphical data compression to leak visual data from other processes — another related-but-distinct attack class.

### 2.7 Confidential Computing (an alternative, heavier-weight solution)
- **What it is:** Running model-serving containers inside a hardware-based Trusted Execution Environment (TEE) — e.g., Confidential Containers (CoCo) — so that both the model and data-in-use are encrypted and protected even from a compromised host OS or hypervisor.
- **Why this project doesn't pursue this as its main approach:** Like MIG, this requires specific hardware/platform support not universally available, and represents a heavier-weight, more complex solution than the lightweight, orchestration-layer software fix this project targets for budget deployments.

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

**Important honest framing:** Because this space already has multiple named, mature frameworks, this project's MCP proxy is explicitly positioned as its **secondary contribution (~30% of effort)**, built using established architectural patterns (interception proxy + RBAC + anomaly detection) rather than claimed as a novel research contribution in its own right. It exists to provide a complete two-layer defense story alongside the genuinely novel GPU-layer work.

---

## 4. The Precise Novelty Argument

**What is explicitly NOT being claimed as novel:**
- The existence of GPU memory remanence as a general concept (documented by NVIDIA, demonstrated by LeftoverLocals on other vendors' hardware).
- The existence of MCP authentication gaps (documented by OWASP, multiple CVEs, and server scans).
- The general architectural pattern of an agent-authorization gateway (multiple existing named frameworks like NeMo Guardrails, MI9, AgentSpec).
- Universal absence or universal presence of physical GPU remanence across all accelerators and drivers.

**What IS being claimed as this project's specific, defensible contribution:**

1. **A pre-registered empirical investigation of cross-tenant VRAM remanence on cloud (Tesla T4) and local GPUs.** We demonstrate that while intra-process CUDA allocations preserve 100% of remnant data ($LR=1.0$), modern patched NVIDIA drivers enforce cross-process physical page-zeroing ($LR=0.0$, `NO_LEAK_OBSERVED`). This proves that physical remanence is **hardware- and driver-conditional**, establishing rigorous empirical evidence in a time-sliced Kubernetes cloud environment.

2. **The Cross-Plane Security Control (CPSI) at the tenant-transition boundary.** The explicit coupling of semantic agent authorization divergence (CDDI), pre-execution resource bounds (PERAI), and output data scanning (RVS) with infrastructure-level GPU admission gating ($CPSI = \max(CDDI, RVS, PERAI_{budget}, LR_{hardware})$). In paired-counterfactual testing, this cross-plane coupling uniquely prevented **58 unsafe tenant transitions** that were missed by every isolated single-plane configuration.

3. **A quantified security-versus-performance tradeoff and threshold-transfer audit.** Rigorously measuring the latency overhead (mean Tenant Transition Setup Overhead TTSO = 0.0860 ms) and demonstrating that while continuous ranking discrimination generalizes across benchmarks (AgentDojo ROC-AUC = 1.0000), static operational thresholds suffer transfer brittleness (1.0000 FPR on benign external cases), providing vital guidance for real-world deployments.

---

## 5. Likely Publication Pathways (honest assessment)

- **Achieved:** Major capstone report, comprehensive experiment replication package, and paper draft (`PAPER_RESULTS_SECTION.md`, `THREAT_MODEL.md`).
- **Target Submission (arXiv preprint & conference workshop):** An arXiv preprint followed by submission to a security/systems workshop or symposium (e.g., IEEE S&P / USENIX Security student/workshop tracks, or regional systems/cloud conferences like COMSNETS).
- **Framing for review:** Reviewers respond well to honest, pre-registered empirical findings (`NO_LEAK_OBSERVED` under tested driver, coupled with 58 unique cross-plane preventions at the admission boundary) rather than overstated "universal" claims. The paper is fully audited against `PAPER_CLAIM_AUDIT_FINAL.md`.

