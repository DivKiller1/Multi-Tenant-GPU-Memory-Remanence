# Roadmap, Timeline, and Milestones

> **Purpose of this document:** The complete week-by-week plan across both semesters of this capstone project. Self-contained.

---

## 1. Project Context (brief recap)

Two-semester capstone: a measurement study of GPU memory isolation between AI-inference tenants, plus an agent tool-call gateway. The week-by-week plan in §3–4 is the original plan, kept for the record; §7 records what actually happened. See `01_Project_Master_Overview.md` for full background.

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
| 1–3 | Build the GPU-layer mitigation: Prototype admission controller in Python (`crossplane/k8s_controller.py`, `gateway/admission_gate.py`) evaluating prior-tenant CPSI and triggering verified sanitization [Implemented]; native Go validating webhook and custom scheduler plugin with node taints [Planned for implementation] | Working admission controller prototype |
| 4–5 | Re-run the Semester 1 exploit script against the now-protected system; confirm the leak is closed; document any edge cases or partial failures | **Core Semester 2 result: proven, working mitigation** |
| 6–8 | Extend the MCP proxy into a full policy-enforcement gateway: add anomaly detection on abnormal tool-call sequences; re-run the confused-deputy scenario and confirm it is now blocked | Working enforcement gateway |
| 9–10 | Build the overhead benchmarking harness: Measure Tenant Transition Setup Overhead (TTSO) via Python harness (`evaluation/benchmark_overhead.py`) [Implemented]; synthetic multi-client Locust load testing [Planned for implementation] | Overhead benchmark data |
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

## 7. What Actually Happened

| Date (2026) | Milestone | Outcome |
|---|---|---|
| Sept 23 | Bare-metal baseline (`experiments/gpu-baseline/`), 3 runs on the team laptop | LR = 0 cross-process |
| Sept 23–24 | Gateway Phase 2 runs 1–5 (AADV, PERAI, RVS) | 10/10 policy test cases correct |
| Oct 3 | Pre-registration fixed (`PREREGISTRATION.md`) | — |
| Oct 4 | T4 pilot (driver 580.178.04), A100 and RTX 4090 spot checks, RTX 2050 local pilot | LR = 0 cross-process everywhere; pilot superseded (`results/pilot_v1/`) |
| Oct 4 | vLLM real-workload evaluation on RTX 4090 (timing CDDI) | FPR 1.53%; sweep TPR 42.5–77.5% |
| Oct 5–6 | **Formal T4 matrix** (driver 595.91.07): 510 trials, pre/post scanner validation | 0 cross-process matches in 420 valid trials; 60 timeouts |
| Oct 6 | Amendment 002 (overlap-aware verdicts); Task 4A allocator study, 180 trials | In-process reuse LR = 1.000 |
| Oct 6 | CUDA MPS run | Stopped at 5 trials when the instance was terminated |
| Oct–Nov | **Reframing to Option C** (isolation-boundary study) | Scrubber and CPSI cascade dropped |
| Nov 26 | Amendment 003: pattern-generator fix (byte-identical, ~25× faster); MPS withdrawn; Task 4B descoped | Rerun of 2 configs pending |
| Nov 26 | Gateway evaluation audit; label-blind AgentDojo re-run | Earlier headline metrics withdrawn; AUC 0.515 / 0.676 |
| Nov 27 | In-process fixes, vLLM tests, per-task gateway policies, prefix-cache timing channel | See Doc 02 §2.7 |
| Nov 27 | CUDA MPS rerun (driver 595.112.07, Amendment 004) | 90/90 valid, 0 matches |
| Nov 28 | Gateway HTTP service with server-side identity; live demo; adaptive-attacker test; InjecAgent | Service reproduces 86.2% / 16.5%; provenance 70.1% under adaptive attack |
| Nov 28 | KV-cache prompt recovery, fill-on-empty defence, live-memory probe (all pre-registered) | Prompt rebuilt 30/30; fill stops one door only; static cache leaks unless reset at request end |

## 8. Status of Success Criteria

- [x] **Cross-process remanence measured** under pre-registered rules on a non-MIG cloud GPU: isolation holds (≤ 3.3% bound, 0/480 valid cross-process trials).
- [x] **In-process remanence demonstrated:** raw CUDA reuse and PyTorch caching allocator return 100% of the previous tenant's data.
- [x] **Two timed-out configurations** rerun at n = 30 on a T4 (driver 595.112.07): 0 matches.
- [x] **In-process LLM serving test (Task 4B):** co-resident code reads the prior tenant's prompt in 30/30 trials.
- [x] **In-process mitigation** (`TenantIsolation`, scrub-on-switch) built and benchmarked: 0/30 leaks, ~1.4 ms per request, no measurable throughput loss.
- [x] **Gateway implemented** and its policy rules verified (10/10 test cases).
- [x] **Gateway evaluated label-blind on real agent traces:** negative result recorded (AgentDojo AUC 0.515).
- [x] **Per-task tool policy** for the gateway and re-evaluation: with argument provenance, 86.2% of successful attacks blocked at 16.5% of benign tasks.
- [x] **Gateway overhead measured:** 0.0860 ms mean, 0.4494 ms P99 (single client).
- ~~Kubernetes scrubbing admission controller~~: *dropped*; no cross-process leak to mitigate on the tested stack.
- [x] **CUDA MPS study:** 90/90 valid trials, 0 matches (sequential clients).

## 9. Remaining Milestones (in order)

1. A dry run of the live demo (`experiments/inprocess_isolation/demo.py`) and the presentation, built on Docs 01–07 and `THREAT_MODEL.md`.
2. Paper: replace the citation placeholders in `paper/draft.md` and choose a venue.
3. Final report: complete the placeholders in `srs_document/`.

Not planned before submission (state as future work): packaging `TenantIsolation` and the vLLM hook as a library; extending `analyze.py` to compute the November reruns and MPS; the tests listed in `THREAT_MODEL.md` §4.
