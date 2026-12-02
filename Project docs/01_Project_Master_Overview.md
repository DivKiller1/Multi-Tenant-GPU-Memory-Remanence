# Project Master Overview

> **Purpose of this document:** The entry point for the project. Read this first. It assumes no prior context.
>
> **Status (November 2026):** The cross-process study (Tesla T4, 480 valid cross-process trials) and the in-process allocator study (180 trials) are complete. The two configurations that timed out were rerun after a generator fix (0 matches). An in-process serving-loop test showed tenant data leaking to co-resident code, and a fix (`TenantIsolation`) removes it at ~1.4 ms per request. The gateway's evaluation was audited and re-run label-blind. The project was reframed from "Kubernetes VRAM scrubber" to **isolation-boundary study** (see §3).

---

## 1. What This Project Is

**Title:** Where GPU Isolation Holds and Where It Breaks: An Empirical Isolation-Boundary Study of Multi-Tenant AI Inference

**In one sentence:** We measure, with a pre-registered experiment, whether one tenant can read GPU memory left behind by another. We find that the NVIDIA driver isolates *processes*, but that memory reuse *inside* a shared inference process leaks completely. We also build and honestly evaluate a security gateway for AI-agent tool calls.

**Project type:** Two-semester undergraduate major capstone (Computer Science Engineering), team of four.

**Team:** Pranav R Nair, Divyanshu Gaur, Sarthak Kamboj, Raghav Sharma
**Faculty mentor:** Dr. Bhavana Kaushik, Dept. of CSE

---

## 2. The Problem

### Background
Running AI models needs expensive GPUs, so providers put many customers ("tenants") on the same physical GPU. Cheaper GPUs such as the NVIDIA T4 cannot be partitioned in hardware (no MIG), so tenants share the GPU by **time-slicing** or by being served from the **same inference process**.

### Question 1: GPU memory remanence
`cudaMalloc()` is documented not to zero memory. If Tenant B allocates GPU memory that Tenant A just released, can B read A's data (prompts, KV cache, weights)? The answer depends on *where* the release happens:
* **Across processes:** the GPU driver reclaims A's pages when A's process exits and could zero them before reuse.
* **Inside one process:** frameworks such as PyTorch keep freed memory in a cache and hand it straight to the next request, with no driver involvement.

### Question 2: AI-agent tool-call exploitation
AI agents call tools (databases, e-mail, payments) through protocols such as MCP. Text an agent reads can carry injected instructions that make it misuse its own permissions (a *confused deputy*). Can a gateway that checks each tool call stop this?

---

## 3. How the Project Changed and Why

The original plan was a Kubernetes admission controller that zeroes GPU memory whenever a tenant's pod ends. The experiment showed the driver already does this across processes: 0 bytes leaked in 480 valid cross-process trials. A scrubber would have fixed a problem that does not occur on the tested stack, so the project was reframed as an **isolation-boundary study**:

| Option | Idea | Decision |
|---|---|---|
| A: Pod scrubber | Zero VRAM on pod exit via a K8s controller | Rejected: the driver already zeroes it; nothing to mitigate |
| B: CPSI cascade | Combine agent risk and hardware leakage into one score | Rejected: hardware leakage measured as 0, so the score collapses; its evaluation was also circular |
| **C: Boundary study + gateway** | Report where isolation holds (process) and breaks (in-process), and evaluate the gateway on its own | **Adopted** |

Full rationale: [`HANDOVER_ARCHITECTURAL_DECISIONS.md`](../HANDOVER_ARCHITECTURAL_DECISIONS.md).

---

## 4. What We Found

### 4.1 Layer 1: GPU memory isolation (primary contribution)

| Boundary | Result |
|---|---|
| **Cross-process** (clean exit, SIGKILL, exit without freeing, 0.1–60 s delay, 256 MiB–4 GiB, CuPy and PyTorch probes) | **0 exact pattern matches** in 480 valid cross-process trials. Pooled over the 90 trials where the probe allocated all free VRAM (guaranteed overlap): leak probability **≤ 3.3%** at 95% confidence. |
| **Concurrent processes** (victim alive) | 0 matches in 30 trials |
| **Same process, raw CUDA** (`same_process_reuse` control) | 100% recovered (LR = 1.000), 30/30 |
| **Same process, PyTorch caching allocator, two tenants** (Task 4A) | 100% of Tenant A's data handed to Tenant B for same-size, smaller-size and LIFO-ordered requests (150/150 trials). 0% when B asks for a larger block (30/30; fresh zeroed pages). |
| **LLM serving loop, two tenants** (Task 4B, Qwen2.5-0.5B, RTX 2050) | Prior tenant's prompt read **as text** by co-resident code in 30/30 trials, also after `empty_cache()`; normal generation unaffected. **TenantIsolation: 0/30**, ~1.4 ms per request, no measurable throughput loss. |

Platform: AWS g4dn.xlarge, NVIDIA Tesla T4, driver 595.91.07, Linux 6.8.0-1066-aws, 2026-10-05. The verdicts follow pre-registered rules (`experiments/t4-remanence/PREREGISTRATION.md` plus Amendments 001–003).

**What it means:** on this stack, the security perimeter for GPU memory is the **process**. Multi-tenant inference servers that pack many users into one process (a common design for throughput) sit inside that perimeter, and their allocators do not scrub between users.

### 4.2 Layer 2: Agent tool-call gateway (secondary contribution)
`gateway/tool_gateway.py` checks each tool call for identity, namespace and privilege violations (AADV/CDDI), estimated cost (PERAI) and sensitive output (RVS).

A November 2026 audit (`evaluation/EVALUATION_VALIDITY_AUDIT.md`) found that earlier headline results leaked the ground-truth label into the gateway's input or built attacks from the gateway's own rules. Those results are withdrawn. The label-blind re-evaluation on AgentDojo (6,775 attacked and 97 benign real agent traces) shows:
* The gateway cannot tell whether an injection is present: **ROC-AUC 0.515**.
* It blocks **91%** of *successful* attacks, but also **56%** of benign tasks, because its only active signal is "the agent used a write-type tool".
* A redesign that plans a per-task tool policy from the user's request, with argument provenance, blocks **86.2%** of successful attacks at **16.5%** of benign tasks. Against a simulated attacker who avoids the wording provenance looks for, it falls to 70.1% (see `gateway/README.md`).
* Measured separately on real vLLM traffic, the timing-based CDDI signal has 1.53% FPR and detects sweep-style probing (42.5–77.5% TPR), but not burst or oracle patterns.

---

## 5. Objectives and Outcomes

| # | Objective | Outcome |
|---|---|---|
| 1 | Measure cross-tenant GPU memory remanence on realistic, non-MIG hardware | **Achieved.** Pre-registered T4 study; cross-process isolation holds (≤ 3.3% bound); in-process reuse leaks completely, including to co-resident code in a real serving loop. Timed-out configurations rerun (0 matches). |
| 2 | Design a mitigation for any leak found | **Achieved, for the in-process leak.** No cross-process leak to mitigate on the tested stack. Built and measured: scrub on tenant switch (`TenantIsolation`, 0/30 leaks, ~1.4 ms per request), per-tenant allocator pools, and a block-manager scrub hook for vLLM. A packaged library is not done. |
| 3 | Build an agent tool-call gateway | **Achieved** (prototype: AADV/CDDI, PERAI, RVS). |
| 4 | Show it stops confused-deputy attacks | **Partially.** With fixed grants it blocks 91% of successful AgentDojo attacks but also 56% of benign tasks. The per-task policy with argument provenance reaches 86.2% / 16.5% (70.1% blocked against a simulated adaptive attacker). Earlier "100% recall" withdrawn. |
| 5 | Report security-versus-performance cost | **Achieved for the gateway:** 0.0860 ms mean, 0.4494 ms P99 per call (single client). |
| 6 | Reproducible artefacts | **Achieved.** Raw logs, pre-registration, analysis scripts, equivalence tests and the label-blind evaluation script are in the repository. |

---

## 6. Abstract

Multi-tenant AI inference often shares one GPU among customers without hardware partitioning. We ask whether one tenant can recover another's data from GPU memory, and where the isolation boundary actually lies. In a pre-registered study on an NVIDIA Tesla T4 (driver 595.91.07), a victim process wrote a unique 64-byte cryptographic pattern to GPU memory, and a separate probe process then searched freshly allocated memory for it. Across 480 valid cross-process trials, covering clean exit, SIGKILL, context leaks, teardown delays up to 60 s, allocation sizes up to 4 GiB and two allocation back-ends, we recovered no data. Over the 90 trials in which the probe allocated all free memory, this bounds the leak probability at 3.3% (95% confidence). In contrast, within one process PyTorch's caching allocator returned 100% of one tenant's freed data to the next tenant in 150 of 150 reuse trials. GPU memory isolation therefore holds at the process boundary on this stack but not inside the shared processes that high-throughput inference servers use. We also evaluate a policy-based tool-call gateway for LLM agents. On label-blind AgentDojo traces it does not detect injection attempts (ROC-AUC 0.515); it blocks 91% of successful attacks at the cost of blocking 56% of benign tasks. This shows that fixed privilege rules are too coarse. A redesign that plans a per-task tool policy and checks argument provenance blocks 86.2% of successful attacks at 16.5% of benign tasks.

---

## 7. Document Set

1. **01_Project_Master_Overview.md** (this document): problem, reframing, findings, abstract
2. **02_Technical_Architecture_and_Methodology.md**: experiment design, components, evaluation method
3. **03_Research_Prior_Art_and_Novelty.md**: literature review and precise contribution claims
4. **04_Roadmap_Timeline_and_Milestones.md**: plan, what happened, remaining milestones
5. **05_Team_Roles_and_Responsibilities.md**: roles and delivered artefacts
6. **06_Infrastructure_and_Setup_Guide.md**: hardware, cloud setup, execution manifest
7. **07_FAQ_Defense_Prep_and_Glossary.md**: anticipated questions and glossary

Each document can be read on its own.
