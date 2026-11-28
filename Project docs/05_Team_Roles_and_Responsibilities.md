# Team Roles and Responsibilities

> **Purpose of this document:** Defines who is responsible for which part of the project, and why the work is divided this way. Self-contained.

---

## 1. Project Context (brief recap)

Two-semester capstone, team of four: a measurement study of GPU memory isolation between AI-inference tenants (primary) and an agent tool-call gateway (secondary). Roles below were defined at the start; §6 records what each role actually delivered after the project was reframed. See `01_Project_Master_Overview.md` for full background.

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
- Write the exploit: CUDA/Python/CuPy scripts that attempt to recover uninitialized VRAM after a tenant pod terminates, proving whether prior-tenant data (weights, KV-cache, prompt tokens) is actually recoverable. Document precisely what category of data leaks.
- **Semester 2:** Build the Kubernetes admission controller / scheduler integration (Python prototype implemented and validated in `crossplane/k8s_controller.py` and `gateway/admission_gate.py`; native Go admission webhook and scheduler plugin planned for production implementation). Re-run the exploit against the protected system to confirm the leak is closed.

**Skills used:** Python, CUDA/CuPy, Kubernetes admission controller internals, low-level systems programming (Go planned for production plugin).

---

### Role 3 — Agent Security Engineer (Secondary Layer)

**Owns:** The MCP/agent tool-call authorization problem — the project's secondary (~30%) contribution.

**Responsibilities:**
- Build the MCP interception gateway: inspect JSON-RPC / REST tool-call traffic between agents and backend tools, implement RBAC scope validation.
- **Semester 2:** Extend the gateway into a full policy-enforcement gateway with anomaly detection on abnormal tool-call sequences; construct realistic attack scenarios (prompt injection, confused-deputy attacks) and confirm the gateway blocks them.

**Skills used:** Python (FastAPI, stdlib), JSON-RPC / REST, basic agent-framework familiarity (e.g., LangGraph/CrewAI), security policy design.

---

### Role 4 — Evaluation, Benchmarking & Documentation Lead

**Owns:** Proving both defenses actually work, and writing the project up.

**Responsibilities:**
- **Semester 1:** Lead the literature review (CVE research, prior art on GPU isolation and MCP security — see `03_Research_Prior_Art_and_Novelty.md`); define the benchmarking methodology upfront; help Roles 2 and 3 design realistic attack test cases.
- **Semester 2:** Run the performance benchmark suite (Tenant Transition Setup Overhead TTSO measured via `evaluation/benchmark_overhead.py`; multi-client Locust load testing planned for production concurrency testing), measuring latency before and after defense. Produce the security-vs-performance tradeoff analysis, write the final report/paper draft, and prepare the demo and presentation materials.

**Skills used:** Python, latency benchmarking / load testing, data analysis, technical writing.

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

## 6. Deliverables & Execution Record (November 2026)

| Role | Delivered | Status |
|---|---|---|
| **Role 1: Infrastructure & Platform** | AWS g4dn.xlarge (Tesla T4) testbed in `ap-south-1` used for the pilot and the formal matrix; cost control (instance terminated after runs); Docker and Kubernetes manifests (`deployment/`, `experiments/t4-remanence/k8s/`) | Testbed executed. K8s manifests written but **not used** for the reported results |
| **Role 2: GPU Security** | Pre-registered harness (`remlib/`, `victim.py`, `probe.py`, `run_matrix.py`); 510-trial cross-process matrix; 180-trial in-process allocator study; Amendments 001–004; pattern-generator fix with equivalence test; November reruns and MPS study; in-process serving-loop, vLLM and defence tests (`experiments/inprocess_isolation/`) | Executed. Admission-gate prototype (`crossplane/`, `gateway/admission_gate.py`) retained but **not a claimed contribution** |
| **Role 3: Agent Security** | Gateway (`gateway/tool_gateway.py`: AADV/CDDI, PERAI, RVS); Phase 2 policy test cases (10/10); per-task policy planner and HTTP service | Implemented. Fixed-grant detection on real traces is a negative result (see Role 4); per-task policy results are in `gateway/README.md`. PERAI's "95.03% accuracy" comes from 12 hand-written test calls and is not cited as a general accuracy |
| **Role 4: Evaluation & Docs** | Statistical analysis (`analyze.py`, Wilson CI, Rule of Three); vLLM real-workload evaluation; gateway overhead benchmark (0.0860 ms mean); **evaluation validity audit** and label-blind AgentDojo re-run; documentation set | Executed. Earlier ablation results (ROC-AUC 0.8741, 58 unique preventions, AgentDojo 100% recall) withdrawn after the audit |
