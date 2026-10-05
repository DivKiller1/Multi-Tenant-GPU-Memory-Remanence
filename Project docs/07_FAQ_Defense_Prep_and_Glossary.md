# FAQ, Defense Preparation, and Glossary

> **Purpose of this document:** A complete glossary of every technical term used across this project, plus the full set of anticipated questions (with answers) that may be asked by faculty, evaluators, or anyone reviewing this project. Self-contained.

---

## 1. Project Context (brief recap)

Two-semester capstone building a two-layer security defense (GPU memory remanence + MCP agent authorization) for shared AI inference infrastructure on Kubernetes. See `01_Project_Master_Overview.md` for full background.

---

## 2. Glossary — Plain-Language Definitions

| Term | Definition |
|---|---|
| **Multi-tenant inference** | Multiple customers' AI workloads running on the same shared hardware instead of dedicated machines, to save cost. |
| **GPU time-slicing** | A GPU-sharing method on Kubernetes where processes simply take turns using the full GPU, one after another, with no memory boundary enforced between them. |
| **NVIDIA MIG (Multi-Instance GPU)** | A hardware feature that physically partitions one GPU into up to 7 fully isolated mini-GPUs, each with dedicated memory — but only available on newer, expensive datacenter GPUs (A100/H100/H200-class). |
| **VRAM remanence** | Data left behind in GPU memory after a process ends, because the memory was not cleared before being reassigned. |
| **`cudaMalloc()`** | The standard CUDA function used to allocate GPU memory — documented to NOT automatically clear/zero that memory. |
| **`cudaMemset()` / `cudaMemsetAsync()`** | CUDA functions used to explicitly clear (zero out) memory — this project's chosen mitigation mechanism. |
| **KV-cache** | An AI model's short-term memory of an ongoing conversation — the actual prompt tokens and generated response tokens — stored in GPU memory during inference. This is part of what can leak between tenants. |
| **MCP (Model Context Protocol)** | A standard protocol that lets AI agents call external tools (databases, APIs, file systems, etc.). |
| **Confused deputy attack** | An attack where a trusted entity (here, an AI agent) is tricked into misusing its own legitimate, valid permissions to perform an unauthorized action. |
| **Prompt injection** | A technique where crafted input text manipulates an AI model/agent into behaving in an unintended way. |
| **JSON-RPC** | The message format used by the Model Context Protocol for tool-call requests and responses. |
| **Admission controller** | A Kubernetes component that intercepts and can act on API requests (such as pod creation or deletion) before they are fully processed. |
| **RBAC (Role-Based Access Control)** | A security model that restricts what an entity (a user, an agent, a tenant) is allowed to do, based on its assigned role or permission scope. |
| **k3s** | A lightweight, single-binary distribution of Kubernetes, used in this project instead of a full managed cluster (like AWS EKS) to reduce cost and complexity. |
| **CVE (Common Vulnerabilities and Exposures)** | A standardized, publicly disclosed identifier for a specific, documented security vulnerability. |
| **CVSS score** | A standardized numerical score (0–10) indicating the severity of a vulnerability; higher is more severe. |
| **vLLM** | An open-source library for high-throughput LLM (large language model) inference serving, used in this project to run the test AI workloads. |
| **Time-to-first-token (TTFT)** | A performance metric measuring how long it takes an AI inference system to produce the first token of its response — used in this project's benchmarking. |
| **Locust** | An open-source load-testing tool considered during design. Actual overhead benchmarking was implemented via `evaluation/benchmark_overhead.py`. |
| **LR (Lexical Recovery)** | The fraction of victim-written bytes that a probe process can match in freshly allocated GPU memory. LR=0.0 means no recoverable data; LR=1.0 means 100% recovered (intra-process control). |
| **RVS (Residual Vulnerability Score)** | A composite output-side risk metric: `RVS = 0.6×SR + 0.4×SSR`. Triggers QUARANTINE if ≥0.30, WARN if ≥0.15. |
| **SR (Semantic Recovery)** | Component of RVS: Bag-of-Words cosine similarity between agent output and a crown-jewel reference corpus. |
| **SSR (Sensitive-String Recovery)** | Component of RVS: regex scan for 9 sensitive data patterns (PII, API keys, tokens, etc.) in agent output. |
| **MTSNR (Mean Time to Safe-Noise Ratio)** | `min{t : RVS(t) < θ}` — the minimum time/passes until residual vulnerability falls below the admission threshold. |
| **AADV (Agent Authorization Divergence Vector)** | A 6-dimensional vector `(D_scope, D_privilege, D_identity, D_sequence, D_persistence, D_resource)` measuring how far an agent's tool call deviates from its authorized behavior. |
| **CDDI (Continuous Divergence Detection Index)** | Weighted norm of AADV. Hard boundary breaches (D_scope, D_privilege, D_identity > 0) spike CDDI to 1.0 immediately. Soft threshold: CDDI ≥ 0.40 → BLOCK. |
| **PERAI (Pre-Execution Resource Amplification Index)** | `C_hat / Q_remaining` — pre-execution cost estimate divided by remaining quota. Validated at 95.03% accuracy. Also enforces per-call hard limit and session budget. |
| **CPSI (Cross-Plane Security Index)** | `CPSI = max(CDDI, RVS, PERAI_budget, LR_hardware)` — the unified cross-plane risk score. CPSI ≥ 0.40 → REQUIRE_SANITIZATION; CPSI < 0.40 → ADMIT_IMMEDIATELY. |
| **TTSO (Tenant Transition Setup Overhead)** | The measured latency cost of the cross-plane admission gate during a tenant-to-tenant GPU handover. Mean TTSO = 0.0860 ms (P99 = 0.4494 ms). |
| **NO_LEAK_OBSERVED** | The pre-registered verdict for the T4 experiment: zero cross-process pattern matches, scanner controls passed. Scoped to the tested hardware/driver configuration. |

---

## 3. Frequently Asked Questions

### Motivation & Real-World Relevance

**Q: Why does this problem matter? Who's actually affected?**
A: Any organization offering shared AI inference infrastructure — cloud AI providers, SaaS platforms with multi-customer AI features, internal enterprise AI platforms serving multiple teams. Cost pressure pushes most organizations toward shared GPU infrastructure, and the specific budget-tier setup this project targets (no MIG, time-sliced) is the default for anyone not running expensive datacenter-class GPUs.

**Q: Is this a real, documented problem, or is it speculative?**
A: It is real and documented. NVIDIA's own CUDA documentation confirms `cudaMalloc()` doesn't zero memory. A directly related, disclosed vulnerability — CVE-2025-23266 ("NVIDIAScape"), CVSS 9.0 — shows GPU container isolation boundaries can be broken with a three-line exploit. On the agent side, CVE-2025-49596 (MCP Inspector RCE, CVSS 9.4) and multiple 2026 security scans finding roughly 38-41% of public MCP servers have no authentication confirm the software-layer problem is industry-wide, not hypothetical.

### GPU / Hardware Layer

**Q: Walk through exactly how the leak happens.**
A: Tenant A's pod runs inference, and its model weights, KV-cache (prompt + response tokens), and activations sit in GPU VRAM during execution. When Tenant A's pod terminates, Kubernetes' GPU time-slicing (no MIG) frees that GPU for the next scheduled pod — but the driver doesn't clear the VRAM first. If Tenant B's pod is scheduled next on that same physical GPU and allocates memory in the same region, B can potentially read A's leftover data before it's overwritten.

**Q: Why doesn't NVIDIA just fix this by making `cudaMalloc()` zero memory automatically?**
A: Performance. Zeroing memory on every single allocation adds latency, and CUDA is designed for maximum throughput. This is a known, accepted design tradeoff — not an oversight. Since NVIDIA won't fix this at the driver level for performance reasons, this project argues the fix needs to happen at the orchestration layer (Kubernetes), where it's possible to be selective about *when* to pay that zeroing cost.

**Q: Why not just tell everyone to use MIG instead of solving this in software?**
A: MIG only works on Ampere-architecture-and-newer NVIDIA datacenter GPUs (A100, H100, H200) — it's not available on cheaper, common GPUs like the T4 or A10G, which is what most budget-constrained deployments actually use. "Just buy expensive hardware" isn't a practical answer for the majority of real deployments — that's precisely the gap this project fills.

**Q: Is MIG even fully secure?**
A: Not entirely — a 2026 USENIX Security paper ("Behind Bars") found that even MIG's hardware partitioning has cross-instance L2 cache interference under certain conditions. This project does not claim to fix that, but notes it to show that even the "gold standard" hardware option isn't perfectly airtight.

**Q: What's the performance cost of the fix?**
A: This is measured directly in Semester 2 via Locust benchmarking — not assumed in advance. The hypothesis is that because the zeroing is "lazy" (only triggered when a node is about to be reused, not continuously), overhead should be limited to the pod-scheduling gap rather than added to every inference request's latency. The actual measured number is reported as part of the project's final results.

**Q: Why AWS g4dn.xlarge specifically?**
A: It uses an NVIDIA T4 GPU, which does not support MIG — this is intentional, not a budget compromise. It forces the testbed into the exact vulnerable configuration (time-sliced, non-MIG) the project's thesis is about, and is also representative of real-world budget-tier deployments.

### Agent / MCP Layer

**Q: What exactly is a "confused deputy" attack in this context?**
A: An AI agent has legitimate permissions to call certain tools (e.g., query a database). An attacker crafts a prompt that manipulates the agent into using those legitimate permissions for an unauthorized purpose — e.g., tricking it into pulling a table it shouldn't and sending the data elsewhere. The agent isn't "hacked" in the traditional sense — it's misused within its own real permissions.

**Q: Isn't this already solved? There are existing frameworks like NeMo Guardrails, MI9, AgentSpec...**
A: Yes, and this project is upfront about that — this layer is intentionally the project's secondary contribution (~30% of effort), built using established patterns rather than claimed as novel. The project's primary, novel contribution is the GPU-memory layer. The agent-layer proxy demonstrates a complete two-layer defense story and rounds out the platform, but does not claim to invent a new agent-security architecture.

### Novelty & Prior Art

**Q: What's actually new here? Be specific.**
A: Two things: (1) A measured, reproduced demonstration of real cross-tenant VRAM leakage specifically in a realistic Kubernetes-orchestrated, time-sliced (non-MIG) multi-tenant inference deployment — most existing academic work is either low-level hardware/driver research or focused on MIG-class hardware, not this specific, common, budget deployment context. (2) A software-only mitigation that doesn't require confidential-computing or MIG hardware — which is the real-world gap, since most existing "fixes" assume hardware most organizations don't have.

**Q: Isn't LeftoverLocals the same vulnerability?**
A: No — important distinction. LeftoverLocals (CVE-2023-4969) affects GPUs from Apple, AMD, Qualcomm, and Imagination; NVIDIA has confirmed its products are NOT affected by that specific vulnerability. This project cites it as related conceptual background, not as something directly reproduced. The targeted issue is the separate, NVIDIA-relevant `cudaMalloc()` non-zeroing behavior.

**Q: If this is such a known issue, why hasn't someone already fixed it at the industry level?**
A: Because the two "clean" fixes both have real costs: MIG requires expensive hardware most deployments don't have, and zeroing memory on every allocation (the naive software fix) hurts performance industry-wide. Nobody has shipped a lightweight, orchestration-level, selective mitigation for the common budget case — that's the specific space this project occupies.

### Methodology & Feasibility

**Q: Why split it 70% GPU-layer / 30% MCP-layer instead of equal effort?**
A: The GPU-layer work is where the project's genuine novel contribution lives, and it's also more technically demanding (systems-level Go/CUDA work). The MCP layer, while a real and necessary part of a complete "multi-tenant AI platform" story, uses more established patterns — so it receives proportionally less time without being cut entirely.

**Q: What's the single biggest risk, and what's the contingency?**
A: Getting reliable, reproducible multi-tenant GPU access and scheduling behavior on AWS — cloud GPU provisioning and time-slicing configuration can be finicky. Contingency: the instance type (g4dn.xlarge) and orchestration layer (k3s, not full EKS) were specifically chosen to minimize moving parts and cost, with budget alerts in place to prevent cost overruns.

**Q: How will success be measured?**
A: Five concrete, binary checkpoints: (1) exploit script successfully extracts recognizable leftover data pre-mitigation; (2) same exploit fails post-mitigation; (3) confused-deputy scenario succeeds against the undefended proxy; (4) same scenario is blocked post-mitigation; (5) a quantified latency/throughput delta is reported for each mitigation. If all five are true, the project has succeeded regardless of the exact numbers.

### Limitations & Honest Caveats

**Q: Does the fix work on GPUs other than NVIDIA?**
A: No — scoped specifically to NVIDIA (CUDA-based) GPUs, since that's the dominant platform for AI inference and where the specific targeted vulnerability (`cudaMalloc()` behavior) applies. AMD/Intel GPU memory management is architecturally different and out of scope.

**Q: Does this scale to a real production cluster with hundreds of nodes?**
A: The testbed validates the mechanism on a small cluster. Scaling behavior (e.g., admission controller performance under high pod churn) is a reasonable next step but outside this project's two-semester scope — flagged explicitly as future work.

**Q: Could an attacker bypass the MCP proxy?**
A: Like any policy-enforcement layer, it is only as strong as its rule coverage — a sufficiently novel attack pattern not covered by the anomaly detection rules could potentially slip through. The project does not claim complete, unbreakable coverage — it demonstrates a working enforcement layer against a defined set of realistic attack scenarios and measures its effectiveness against those specifically.

**Q: Is this project creating a security/hacking risk by publishing it?**
A: No — the exploit scripts are built and run entirely against the project's own self-provisioned, isolated AWS testbed, not against any real production system or third-party infrastructure. This is standard security-research methodology (build the attack to validate the defense), and no real user data or external systems are ever involved.

### Team & Process

**Q: Who's doing what?**
A: Four roles — Infrastructure Engineer (AWS/K8s testbed, cost management), GPU Security Engineer (exploit + admission controller/scheduler mitigation — primary contribution), Agent Security Engineer (MCP proxy + RBAC enforcement — secondary contribution), Evaluation & Documentation Lead (literature review, benchmarking, final report). Full details in `05_Team_Roles_and_Responsibilities.md`.

### Curveball Questions

**Q: If given unlimited budget, what would be done differently?**
A: Test across more GPU types (A10G, L4, consumer cards) to show the vulnerability and mitigation generalize beyond the T4, and run the benchmark at real production-scale pod churn rates rather than on a small testbed.

**Q: How is this different from just encrypting everything?**
A: Encryption protects data at rest and in transit, but here the data is actively in use in GPU memory during inference — that's precisely the case confidential computing (TEEs) targets, but that requires specialized hardware most budget deployments don't have. This project's software mitigation (zeroing between uses) is the practical alternative when encryption-in-use hardware isn't available.

**Q: Why should undergraduate students be able to find something professional security researchers haven't?**
A: This project is not claiming to discover a new attack — the vulnerability class is already documented (NVIDIA's own docs, related CVEs). The contribution is applying and measuring it in a specific, underexplored deployment context (Kubernetes-orchestrated, budget, time-sliced) and building a practical mitigation for that context — an appropriate, achievable engineering and applied-measurement contribution for a two-semester capstone.

---

## 4. Key Facts Reference (for quick lookup)

### CVEs & Vulnerabilities
- **CVE-2025-23266** ("NVIDIAScape") — NVIDIA Container Toolkit escape, CVSS 9.0, exploitable with ~3 lines in a Dockerfile, no credentials needed.
- **CVE-2025-49596** — MCP Inspector RCE, CVSS 9.4, discovered by Oligo Security.
- **~38–41%** of scanned public MCP servers have no authentication (multiple independent 2026 scans).
- **MIG** supports up to **7 partitions**, only on Ampere-and-newer datacenter GPUs (A100/H100/H200) — not on T4/A10G/L4.
- **LeftoverLocals (CVE-2023-4969)** — affects Apple/AMD/Qualcomm/Imagination GPUs; NVIDIA confirmed **not affected**. Cited as background, not direct prior art.

### Infrastructure
- **Primary experiment hardware:** AWS g4dn.xlarge (NVIDIA Tesla T4, 16 GiB VRAM, no MIG support) — chosen deliberately for the targeted vulnerable configuration.
- **Local pilot hardware:** NVIDIA GeForce RTX 2050 Laptop GPU (4 GiB VRAM, Windows 11 WDDM).
- **Preliminary bare-metal run:** NVIDIA GeForce RTX 3050 Laptop GPU — 3 trials, LR=0.0.
- **Orchestration:** k3s, not full EKS (saves the flat ~$73/month EKS control-plane fee, unnecessary for a single-node testbed).
- **T4 instance:** `i-0cdaafa7d0b9f5a2a`, region `ap-south-1`, state: `stopped`.

### GPU Experiment Results (Pre-Registered & Cross-Architecture)
- **Pre-registered verdict:** `NO_LEAK_OBSERVED` on AWS Tesla T4 (Driver 580.178.04, CUDA 13.0, Kernel 6.8.0-1066-aws)
- **Cross-process LR:** 0.000000 across all configurations (baseline, exit_sigkill, probe_all_free_vram, concurrent_victim_alive)
- **Intra-process control:** LR=1.000000 (`same_process_reuse`) — proves scanner is valid and the driver zeroes cross-process pages only
- **Largest probe:** `probe_all_free_vram` — 13,616 MiB scanned, 3,485,888 pages, 0 matches
- **Cross-Architecture Replication:**
  - **A100-PCIE-40GB:** $LR = 0.000000$ (Ampere SM 8.0, Driver 595.71.05, CUDA 13.2, ECC enabled hardware scrubbing)
  - **RTX 4090:** $LR = 0.000000$ (Ada Lovelace SM 8.9)
  - **RTX 2050 (local pilot) & RTX 3050:** $LR = 0.000000$

### CPSI / Agent Evaluation Results
- **Full CPSI ROC-AUC:** 0.8741 (internal synthetic test set, 1,000 cases; calibrated threshold)
- **Full CPSI PR-AUC:** 0.9761
- **Full CPSI Recall:** 0.6579 (at evaluated threshold, FPR=0.0)
- **Agent+Resource (best recall):** Recall=0.7318, FPR=0.0559
- **AgentDojo Full CPSI (Calibrated):** ROC-AUC=1.0000, Recall=1.0 at FPR=0.0 (6,775/6,775 attacks detected)
- **Real-Workload vLLM (RTX 4090):** 1,000 ShareGPT sessions evaluated under vLLM serving
- **Model Scale Generalizability:** Zephyr-7B-beta (196 sessions, $\text{FPR} = 0.0\%$, mean CDDI = 0.2663; confirms conservative scoring at 7B scale)
- **Unique cross-plane preventions:** 58 unsafe tenant transitions prevented by combined planes only (Resource+Infrastructure pair)
- **PERAI accuracy:** 95.03% (mean estimation error 4.97%)
- **TTSO (Tenant Transition Setup Overhead):** Mean=0.0860 ms, P99=0.4494 ms
