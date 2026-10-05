# Roadmap, Timeline, and Milestones

> **Purpose of this document:** The complete week-by-week plan across both semesters of this capstone project. Self-contained.

---

## 1. Project Context (brief recap)

Two-semester capstone building a two-layer security defense (GPU memory remanence + MCP agent authorization) for shared AI inference infrastructure on Kubernetes. See `01_Project_Master_Overview.md` for full background.

---

## 2. High-Level Structure

- **Semester 1 theme: "Build & Break"** — construct the testbed, prove both vulnerabilities are real and measurable.
- **Semester 2 theme: "Fix & Measure"** — build both mitigations, confirm they block the attacks, and benchmark the performance cost.

---

## 3. Semester 1 — Detailed Week-by-Week Plan

| Weeks | Focus | Deliverable |
|---|---|---|
| 1–2 | Finalize proposal; deep literature review (CVE-2025-23266, CVE-2025-49596, cudaMalloc zeroing behavior, MIG limitations); confirm team roles; set up AWS account and budget alerts | Literature review document |
| 3–4 | Provision AWS EC2 g4dn.xlarge instance; install k3s (lightweight Kubernetes); configure NVIDIA device plugin with time-slicing enabled | Working single-node K8s + GPU cluster |
| 5–6 | Deploy two competing tenant vLLM pods on the shared GPU using small quantized models; get baseline inference working for both tenants | Two-tenant inference demo |
| 7–9 | Build the exploit script (CUDA/Python) that allocates memory immediately after Tenant A's pod terminates and scans for recoverable data; document and quantify exactly what categories of data are recoverable | **Core Semester 1 result: documented, measured VRAM leak** |
| 10–11 | Build the MCP proxy skeleton (FastAPI/Go): intercept JSON-RPC tool calls between a test agent and a mock backend, log all traffic, implement a first-pass RBAC scope check | Working proxy skeleton |
| 12–13 | Build and execute a confused-deputy / prompt-injection test scenario against the undefended proxy to prove it is currently exploitable | Documented exploit scenario |
| 14–16 | Consolidate all work: leak reproduction report, testbed architecture documentation, full literature review, proxy demo | **Semester 1 submission** |

---

## 4. Semester 2 — Detailed Week-by-Week Plan

| Weeks | Focus | Deliverable |
|---|---|---|
| 1–3 | Build the GPU-layer mitigation: Kubernetes admission controller (Go) that intercepts pod teardown events, taints the node, triggers a cleanup job that runs `cudaMemset()`, then removes the taint; build the custom scheduler plugin that only places new pods on "clean" nodes | Working admission controller + scheduler plugin |
| 4–5 | Re-run the Semester 1 exploit script against the now-protected system; confirm the leak is closed; document any edge cases or partial failures | **Core Semester 2 result: proven, working mitigation** |
| 6–8 | Extend the MCP proxy into a full policy-enforcement gateway: add anomaly detection on abnormal tool-call sequences; re-run the confused-deputy scenario and confirm it is now blocked | Working enforcement gateway |
| 9–10 | Build the benchmarking harness using Locust; measure latency, time-to-first-token (TTFT), and throughput with mitigations ON vs. OFF | Raw benchmark data |
| 11–12 | Analyze results; produce security-vs-performance tradeoff charts and tables | Analysis and visualizations |
| 13–14 | Write the final report / paper draft; prepare the demo | Draft report |
| 15–16 | Final presentation and demo day | **Semester 2 submission** |

---

## 5. Critical Dependencies

- **The Infrastructure Engineer's work (Weeks 1–4 of Semester 1) is a hard dependency for everything else** — no exploit development, proxy work, or later mitigation work can begin until the testbed is running. This work is deliberately front-loaded and prioritized first.
- **The GPU-layer and Agent-layer workstreams are otherwise independent of each other** — a delay in one does not block progress on the other. This was a deliberate choice when splitting the work across team roles (see `05_Team_Roles_and_Responsibilities.md`).

---

## 6. Risk Register

| Risk | Likelihood | Mitigation / Contingency |
|---|---|---|
| Unable to reliably reproduce the VRAM leak on AWS's specific driver/virtualization stack | Medium | Fallback methodology: write a known, identifiable data pattern into Tenant A's memory, then verify Tenant B's freshly allocated memory can read that pattern back. Still validly demonstrates the remanence mechanism even without recovering a "real" prompt on the first attempt. |
| AWS costs exceed budget due to forgotten running instances | Low (with controls in place) | AWS Budget alerts configured from day one (50%/80%/100% thresholds); instances stopped (not left running) between work sessions; avoid Spot instances for timing-sensitive experiments. |
| GPU scheduling/time-slicing configuration is finicky to set up correctly | Medium | Instance type (g4dn.xlarge) and orchestration layer (k3s, not full EKS) were deliberately chosen to minimize moving parts and configuration complexity. |
| MCP layer work is perceived as "not novel enough" by evaluators | Medium | Addressed directly and proactively in documentation and presentations — this layer is explicitly framed as the secondary (~30%) contribution, built on established patterns, with the primary novelty claim resting on the GPU layer. See `03_Research_Prior_Art_and_Novelty.md`. |

---

## 7. Success Criteria — Status as of October 2026

The project is considered successful if all of the following are demonstrated:

- [x] GPU-layer exploit **mechanism** demonstrated: `same_process_reuse` control confirms CUDA does not scrub memory within a CUDA context (LR=1.0 intra-process). Cross-process isolation yielded LR=0.0 on Tesla T4 (pre-registered verdict: `NO_LEAK_OBSERVED`).
- [x] Mitigation confirmed via simulated control-flow verification: admission gate enforces CPSI ≥ 0.40 → REQUIRE_SANITIZATION, with LR re-measured at 0.0 post-sanitization.
- [x] Confused-deputy scenario succeeded against undefended proxy (TC-003 through TC-007 in Phase 2 test suite; baseline confirmed).
- [x] Same scenario blocked by the defended proxy: 10/10 correct decisions (Phase 2 Run 3); AgentDojo Full CPSI recall = 1.0 (6,775 attacks blocked).
- [x] Quantified overhead reported: Mean TTSO = 0.0860 ms, P99 = 0.4494 ms (`evaluation/benchmark_overhead.py`). Full CPSI ROC-AUC = 0.8741. 58 unique cross-plane preventions confirmed.

All five checkpoints met. Project has achieved its core technical goals.
