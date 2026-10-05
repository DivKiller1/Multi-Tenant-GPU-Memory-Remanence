# Project Master Overview: Secure Multi-Tenant AI Inference Platform

> **Purpose of this document:** This is the top-level entry point for understanding this project. Read this first before any of the other documents in this set. It is written to be fully self-contained — no prior context about the project is assumed.
>
> **Project Execution Status (October 2026):** All four phases are COMPLETE and VALIDATED. Formal GPU remanence experiments completed on AWS Tesla T4 (`NO_LEAK_OBSERVED`, driver-level zeroing confirmed); cross-plane control (CPSI) implemented and evaluated (ROC-AUC 0.8741, 58 unique preventions, TTSO mean 0.0860 ms).

---

## 1. What This Project Is

**Title:** Secure Multi-Tenant AI Inference Platform: Mitigating GPU Memory Remanence and Agentic Tool-Call Exploitation in Kubernetes-Orchestrated Environments

**In one sentence:** We investigate GPU memory remanence across physical processes in shared AI infrastructure and implement an Identity-Bound Cross-Plane Security Control (CPSI) in Kubernetes environments that couples agent behavioral authorization, resource bounds, and GPU lifecycle gating.

**Project type:** Two-semester undergraduate major capstone project (Computer Science Engineering), built by a team of four students.

**Team:** Pranav R Nair, Divyanshu Gaur, Sarthak Kamboj, Raghav Sharma
**Faculty mentor:** Dr. Bhavana Kaushik, Dept. of CSE

---

## 2. The Problem, Explained From Scratch

### Background context
Running AI models (large language models, inference servers) requires expensive GPU hardware. To control costs, organizations don't give every customer/user their own dedicated GPU — instead, they run many customers' AI workloads on the same shared physical GPU server. This is called **multi-tenant inference**, and it's done using orchestration software, most commonly **Kubernetes**.

This cost-saving approach introduces two distinct security problems:

### Problem 1 — The Hardware Layer: GPU Memory Remanence

When a customer's AI inference session ends, the GPU's memory (VRAM) is supposed to be ready for the next customer. However:

- NVIDIA's own CUDA programming documentation confirms that the `cudaMalloc()` function — the standard way to allocate GPU memory — **does not clear or zero out that memory automatically**. This is a known, intentional design choice (zeroing memory on every allocation would add latency and hurt performance), not a bug.
- On **GPU time-slicing** (the common, budget-friendly way to share a GPU across multiple users on Kubernetes — where processes simply take turns using the full GPU), there is **no memory isolation boundary** between tenants at all.
- Practical consequence: when Tenant A's AI session ends and Tenant B's session starts on the same physical GPU, B can potentially allocate memory and read whatever A left behind — which could include A's actual prompts, the AI's generated responses (collectively called the "KV-cache"), and even pieces of the AI model's weights.

**This is not theoretical.** A real, disclosed vulnerability called **CVE-2025-23266** ("NVIDIAScape"), with a severity score of 9.0 out of 10, showed that an attacker could escape a GPU container's isolation boundary using an exploit as short as three lines of code, requiring no special credentials.

### Problem 2 — The Software Layer: AI Agent Tool-Call Exploitation

Modern AI systems increasingly use **"agents"** — AI assistants that can take real actions, like querying a database, calling an API, or executing a tool, instead of just generating text. These agents connect to external tools using a standard called the **Model Context Protocol (MCP)**.

The problem: a large share of MCP servers deployed in the real world have **no authentication at all**. Independent security scans in 2026 found that roughly **38–41% of publicly accessible MCP servers accept requests with zero authentication checks**.

This opens the door to a **"confused deputy" attack**: an attacker crafts a malicious input (a prompt injection) that tricks the AI agent into misusing its own legitimate permissions — for example, getting it to pull confidential data from a database it's technically allowed to access, and send that data somewhere it shouldn't go. The agent isn't "hacked" in a traditional sense; it's manipulated into misusing real, valid permissions it already has.

**This is also not theoretical.** A real, disclosed vulnerability called **CVE-2025-49596** (MCP Inspector Remote Code Execution), with a severity score of 9.4 out of 10, showed that a widely-used MCP developer tool had no authentication, letting an attacker achieve remote code execution just by getting a developer to visit a malicious webpage.

### Why existing solutions don't fully solve this

NVIDIA does offer a proper hardware-level fix for the GPU problem, called **Multi-Instance GPU (MIG)**, which physically partitions one GPU into up to seven fully isolated instances, each with its own dedicated memory. This works well — **but it is only available on newer, expensive datacenter-class GPUs (NVIDIA Ampere architecture and newer: A100, H100, H200-class hardware)**. It is not available on cheaper, widely-used GPUs like the NVIDIA T4, A10G, or L4 — which is what most cost-conscious organizations (and this project's own test environment) actually use.

This is the core gap: **the only fully solid hardware fix requires hardware most real deployments don't have, and software-only fixes haven't been practically built and benchmarked for this specific, common deployment scenario (Kubernetes-orchestrated, time-sliced, non-MIG GPUs).**

On the agent side, while several guardrail/authorization frameworks already exist in industry (NeMo Guardrails, MI9, AgentSpec, and others — see the Research document for details), this project builds a lightweight, self-contained version of that pattern rather than claiming to invent a new one — it is intentionally the smaller, secondary contribution of this project.

---

## 3. What We Have Built and Validated

A working, cross-plane defense system deployed on a Kubernetes testbed:

1. **Hardware Remanence Investigation & Admission Gate (Primary Layer):**
   - Conducted a formal, pre-registered experimental investigation on an **AWS Tesla T4** (`g4dn.xlarge`, Driver 580.178.04) and local GPUs (RTX 2050, RTX 3050).
   - Validated that intra-process CUDA memory reuse retains 100% data ($LR=1.000000$), demonstrating that uninitialized allocations preserve remnant memory within a CUDA context.
   - Confirmed that patched NVIDIA drivers scrub cross-process physical pages upon process exit/SIGKILL ($LR=0.000000$, verdict: `NO_LEAK_OBSERVED`), proving remanence is **hardware- and driver-conditional**.
   - Built a Kubernetes **cross-plane admission gate** and controller that does not assume driver compliance, dynamically triggering verifiable sanitization (VRAM zeroing) whenever prior tenant risk exceeds the admission threshold ($\theta = 0.40$).

2. **Agent Divergence & Resource Control Gateway (Secondary Layer):**
   - An interception gateway evaluating 6-dimensional Agent Authorization Divergence (AADV/CDDI: scope, privilege, identity, sequence, persistence, resource).
   - Pre-Execution Resource Amplification Index (PERAI) enforcing token and call budgets with 95.03% estimation accuracy.
   - Residual Vulnerability Score (RVS) scanning outputs for semantic similarity and 9 regex sensitive-data patterns.

3. **Cross-Plane Synthesis (CPSI):**
   - Synthesizes risk across all planes: $CPSI = \max(CDDI, RVS, PERAI_{budget}, LR_{hardware})$.
   - Evaluated on 1,500 internal test cases and external benchmarks (AgentDojo, InjecAgent), achieving ROC-AUC 0.8741 (internal) and 1.0000 (AgentDojo), uniquely preventing 58 unsafe tenant transitions with a mean setup overhead of just 0.0860 ms.

---

## 4. Objectives and Outcomes

| # | Objective | Outcome / Status |
|---|-----------|------------------|
| 1 | Quantitatively evaluate cross-tenant GPU VRAM remanence on realistic time-sliced hardware | **Achieved:** Formal pre-registered study on AWS Tesla T4 (Driver 580.178.04) and RTX 2050; intra-process leak proved ($LR=1.0$), cross-process zeroing confirmed ($LR=0.0$, `NO_LEAK_OBSERVED`). |
| 2 | Design and implement software-only mitigation and admission control | **Achieved:** Kubernetes crossplane controller and admission gate enforcing verifiable sanitization based on CPSI risk scores. |
| 3 | Design and implement agent authorization gateway enforcing RBAC and anomaly detection | **Achieved:** Gateway implementing AADV/CDDI (6 dims), PERAI (95.03% accuracy), and RVS (SR+SSR). |
| 4 | Demonstrate prevention of confused-deputy and resource exhaustion attacks | **Achieved:** Phase 2 test suite (10/10 correct), AgentDojo (100% attack recall, 6,775 attacks prevented), 58 unique cross-plane preventions. |
| 5 | Benchmark and report security-versus-performance tradeoff | **Achieved:** Mean Tenant Transition Setup Overhead (TTSO) measured at 0.0860 ms (P99 = 0.4494 ms) via `evaluation/benchmark_overhead.py`. |
| 6 | Produce reproducible testbed and defense toolkit on commodity infrastructure | **Achieved:** Monorepo with Docker, K8s manifests, evaluation scripts, and replication packages. |

---

## 5. Abstract (Submission-Ready Version)

Shared GPU infrastructure for AI inference faces multi-layer security risks. At the infrastructure layer, Kubernetes GPU sharing via time-slicing lacks hardware-enforced memory isolation boundaries, creating potential cross-tenant memory remanence on unpatched or heterogeneous accelerator fleets. At the semantic layer, autonomous AI agents accessing tools via protocols such as the Model Context Protocol (MCP) frequently operate without enforced authorization boundaries, leaving systems vulnerable to prompt injection, confused-deputy privilege escalation, and resource amplification.

This project designs, implements, and evaluates an **Identity-Bound Cross-Plane Security Control** system for Kubernetes-orchestrated multi-tenant AI accelerators. The system couples agent authorization telemetry (AADV/CDDI), pre-execution resource bounds (PERAI), and output residual vulnerability analysis (RVS) with an infrastructure-level admission gate via the Cross-Plane Security Index ($CPSI = \max(CDDI, RVS, PERAI_{budget}, LR_{hardware})$). A pre-registered empirical investigation on NVIDIA Tesla T4 and local GPUs establishes that while intra-process CUDA allocation preserves 100% of uninitialized data ($LR=1.0$), modern patched NVIDIA drivers enforce cross-process zeroing ($LR=0.0$, `NO_LEAK_OBSERVED`), confirming remanence is hardware- and driver-conditional. Evaluated across 1,500 internal test cases and external benchmarks (AgentDojo, InjecAgent), Full CPSI achieves an ROC-AUC of 0.8741 (1.0000 on AgentDojo), uniquely preventing 58 unsafe tenant transitions that bypass isolated single-plane defenses, while adding a negligible mean setup overhead of 0.0860 ms.

---

## 6. How This Document Set Is Organized

This overview is one of several documents describing this project in full:

1. **01_Project_Master_Overview.md** (this document) — the problem, the solution, objectives, abstract
2. **02_Technical_Architecture_and_Methodology.md** — exactly how each component works, tech stack, step-by-step build methodology
3. **03_Research_Prior_Art_and_Novelty.md** — full literature review, every CVE and prior academic work referenced, and the precise novelty argument
4. **04_Roadmap_Timeline_and_Milestones.md** — full week-by-week plan across both semesters
5. **05_Team_Roles_and_Responsibilities.md** — who does what, and why the work is split that way
6. **06_Infrastructure_and_Setup_Guide.md** — the exact AWS/Kubernetes setup, instance choices, and reasoning
7. **07_FAQ_Defense_Prep_and_Glossary.md** — anticipated questions (with answers) and plain-language definitions of every technical term used across this project

Each document is self-contained and can be read independently.
