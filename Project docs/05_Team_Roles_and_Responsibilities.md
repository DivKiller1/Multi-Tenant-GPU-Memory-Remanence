# Team Roles and Responsibilities

> **Purpose of this document:** Defines who is responsible for which part of the project, and why the work is divided this way. Self-contained.

---

## 1. Project Context (brief recap)

Two-semester capstone, team of four, building a two-layer security defense (GPU memory remanence + MCP agent authorization) for shared AI inference infrastructure. See `01_Project_Master_Overview.md` for full background.

---

## 2. Team Members

- **Pranav R Nair**
- **Divyanshu Gaur**
- **Sarthak Kamboj**
- **Raghav Sharma**

**Faculty mentor:** Dr. Bhavana Kaushik, Department of CSE

---

## 3. The Four Roles

### Role 1 — Infrastructure & Platform Engineer

**Owns:** The Kubernetes testbed that everything else depends on.

**Responsibilities:**
- Provision and configure the Kubernetes cluster (k3s on AWS EC2 GPU instances).
- Set up the NVIDIA device plugin with time-slicing enabled.
- Get multiple tenant pods running vLLM on a shared, non-MIG GPU.
- Handle AWS cost management: budget alerts, instance start/stop discipline, region selection.
- Set up basic cluster networking, RBAC namespaces, and monitoring.
- **Semester 2:** Support deployment and integration of both the GPU admission controller and the MCP proxy into the live cluster; keep the testbed stable during benchmarking runs.

**Skills used:** Kubernetes, AWS, Docker, NVIDIA Container Toolkit.

**Why this role goes first:** Nothing else in the project — exploit development, proxy work, mitigation implementation — can begin until this testbed exists and is stable. This is a hard, blocking dependency, which is why this role's work is front-loaded into the first four weeks of Semester 1.

---

### Role 2 — GPU Security Engineer (Primary Layer)

**Owns:** The core GPU memory remanence problem — this is the project's primary (~70%) contribution.

**Responsibilities:**
- Write the exploit: CUDA/Python scripts that attempt to recover uninitialized VRAM after a tenant pod terminates, proving whether prior-tenant data (weights, KV-cache, prompt tokens) is actually recoverable. Document precisely what category of data leaks.
- **Semester 2:** Build the Kubernetes admission controller / scheduler plugin (in Go) that enforces memory sanitization or tenant-aware placement on pod scheduling and teardown. Re-run the exploit against the protected system to confirm the leak is closed.

**Skills used:** Go, CUDA/Python, Kubernetes admission controller internals, low-level systems programming.

---

### Role 3 — Agent Security Engineer (Secondary Layer)

**Owns:** The MCP/agent tool-call authorization problem — the project's secondary (~30%) contribution.

**Responsibilities:**
- Build the MCP interception proxy: inspect JSON-RPC tool-call traffic between agents and backend tools, implement RBAC scope validation.
- **Semester 2:** Extend the proxy into a full policy-enforcement gateway with anomaly detection on abnormal tool-call sequences; construct realistic attack scenarios (prompt injection, confused-deputy attacks) and confirm the proxy blocks them.

**Skills used:** Python (FastAPI) or Go/Rust, JSON-RPC, basic agent-framework familiarity (e.g., LangGraph/CrewAI), security policy design.

---

### Role 4 — Evaluation, Benchmarking & Documentation Lead

**Owns:** Proving both defenses actually work, and writing the project up.

**Responsibilities:**
- **Semester 1:** Lead the literature review (CVE research, prior art on GPU isolation and MCP security — see `03_Research_Prior_Art_and_Novelty.md`); define the benchmarking methodology upfront; help Roles 2 and 3 design realistic attack test cases.
- **Semester 2:** Run the full performance benchmark suite (Locust) across both mitigations, measuring latency/TTFT/throughput before and after each defense. Produce the security-vs-performance tradeoff analysis, write the final report/paper draft, and prepare the demo and presentation materials.

**Skills used:** Python, Locust / load-testing, data analysis, technical writing.

---

## 4. Why the Work Is Split This Way

- **Role 1's work is a dependency for everyone else**, so it starts immediately and transitions into a support/stability role through Semester 2 once the testbed is running.
- **Roles 2 and 3 map directly onto the project's two attack layers**, so each owns a complete, independently demonstrable piece of the project. Neither's work is blocked waiting on the other's core logic — a deliberate design choice to reduce schedule risk.
- **Role 4 stays one step ahead in Semester 1** (planning the evaluation methodology before there's anything concrete to evaluate yet) and becomes the integration point in Semester 2, when everyone's components need to be measured together and written up as a coherent final result.
- **The 70/30 effort split between Roles 2 and 3** reflects where the project's genuine novel contribution lives (see `03_Research_Prior_Art_and_Novelty.md` for the full justification) — the GPU layer is both more technically demanding and less covered by existing published/industry solutions, so it receives proportionally more time and is treated as the project's primary deliverable.

---

## 5. Handling Schedule Risk

If a team member's component falls behind schedule:
- A delay in Role 2 (GPU layer) or Role 3 (Agent layer) does **not** block the other, since they are architecturally independent.
- A delay in Role 1 (Infrastructure) is the highest-risk scenario, since it blocks all other work — this is why it is prioritized first and given the most schedule buffer in the Semester 1 plan (see `04_Roadmap_Timeline_and_Milestones.md`).
- Role 4 should maintain visibility into both Role 2 and Role 3's progress throughout, since their Semester 2 benchmarking work depends on both mitigations being functionally complete.

---

## 6. Deliverables & Execution Record (Status: October 2026)

All four team roles successfully completed their planned engineering and research deliverables:

| Role | Team Member(s) Focus | Key Delivered Artifacts in Codebase |
|---|---|---|
| **Role 1: Infrastructure & Platform** | Cloud & cluster testbed, containerization | - AWS EC2 `g4dn.xlarge` (Tesla T4) provisioned in `ap-south-1`<br>- Container infrastructure (`deployment/docker/Dockerfile.*`, `docker-compose.yaml`)<br>- Kubernetes manifests (`deployment/kubernetes/`, `experiments/t4-remanence/k8s/`)<br>- Strict cost controls (instance `i-0cdaafa7d0b9f5a2a` stopped after trial execution) |
| **Role 2: GPU Security** | Remanence investigation, allocator bypass, admission gate | - Preliminary bare-metal suite (`experiments/gpu-baseline/`)<br>- Formal pre-registered T4 study (`experiments/t4-remanence/`), including `remlib/` (CuPy allocator, cryptographic pattern, streaming scanner)<br>- Pre-registered verdict: `NO_LEAK_OBSERVED` (`COMPREHENSIVE_EXPERIMENT_RESULTS.md`)<br>- Admission gate and sanitization verification engine (`gateway/admission_gate.py`, `crossplane/k8s_controller.py`) |
| **Role 3: Agent Security** | AADV/CDDI, PERAI resource gate, RVS output quarantine | - Multi-plane agent gateway (`gateway/tool_gateway.py`)<br>- 6-dimensional AADV & CDDI continuous detector<br>- Pre-execution token estimator (`gateway/perai.py`, 95.03% accuracy)<br>- Output residual analyzer (`gateway/rvs.py`, SR + SSR)<br>- Cross-Plane Security Index engine (`gateway/cpsi.py`) |
| **Role 4: Evaluation & Docs** | Rigorous evaluation, benchmarking, paper draft | - End-to-end setup overhead benchmark (`evaluation/benchmark_overhead.py`, TTSO = 0.0860 ms)<br>- Cross-plane ablation suite (`evaluation/cross_plane_ablation.py`, 58 unique preventions, ROC-AUC 0.8741)<br>- External validation harnesses (`external_validation/` on AgentDojo & InjecAgent)<br>- Paper results section (`PAPER_RESULTS_SECTION.md`) & audited threat model (`THREAT_MODEL.md`) |

