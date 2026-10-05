# Technical Architecture and Methodology

> **Purpose of this document:** This explains exactly how the system works, what each component does, and the step-by-step methodology for building and testing it. Self-contained — written for a reader with no prior context on this project.

---

## 1. Project Context (brief recap)

This project builds a two-layer security defense for shared ("multi-tenant") AI inference infrastructure running on Kubernetes:

- **Layer 1 (GPU/hardware):** Defends against data leaking between tenants through uncleared GPU memory.
- **Layer 2 (Agent/software):** Defends against AI agents being tricked into misusing their tool permissions.

See `01_Project_Master_Overview.md` for the full problem background if needed.

---

## 2. System Architecture Overview

The system runs on a single Kubernetes cluster, hosted on an AWS EC2 GPU instance, with two parallel defense layers operating side by side:

```
┌─────────────────────────────────────────────────────────────────────┐
│                  Kubernetes (k3s) Orchestrator                      │
│                    AWS EC2 g4dn.xlarge (NVIDIA T4)                  │
│                                                                       │
│  ┌─────────────── LAYER 1: Hardware Defense ───────────────┐        │
│  │                                                            │        │
│  │  Tenant Pod A ──┐                                        │        │
│  │  (AI Workload)  ├──► Admission Controller ──► GPU Node   │        │
│  │  Tenant Pod B ──┘      (checks node taint        ▲        │        │
│  │  (AI Workload)          before scheduling)       │        │        │
│  │                                            cudaMemset()   │        │
│  │                                            on pod exit    │        │
│  └────────────────────────────────────────────────────────┘        │
│                                                                       │
│  ┌─────────────── LAYER 2: Software Defense ────────────────┐       │
│  │                                                            │       │
│  │  Agent Client ──► Interception Proxy ──► MCP Server       │       │
│  │   (tool call)      (FastAPI/Go)                            │       │
│  │                     Validates JSON-RPC payload,            │       │
│  │                     permissions & auth rules,               │       │
│  │                     blocks direct/unauthorized calls         │       │
│  └────────────────────────────────────────────────────────┘       │
└─────────────────────────────────────────────────────────────────────┘
```

---

## 3. Layer 1 — GPU Memory Defense (Primary Contribution, ~70% of effort)

### 3.1 The exact mechanism of the vulnerability

1. An AI inference workload (e.g., a vLLM-served language model) runs inside a Kubernetes pod.
2. During inference, GPU VRAM holds: the model's weights, the **KV-cache** (a running record of the conversation — the actual prompt tokens and generated response tokens), and intermediate activation tensors.
3. When the pod terminates (the tenant's session ends), Kubernetes frees the GPU for reuse.
4. On **GPU time-slicing** (the sharing mode used when NVIDIA MIG hardware partitioning isn't available), there is no hardware-enforced memory boundary between tenants — processes simply take turns on the full GPU.
5. NVIDIA's `cudaMalloc()` function, used to allocate GPU memory, does **not** zero/clear that memory before handing it to the next process.
6. **Result:** if a new tenant's pod is scheduled onto that same physical GPU and allocates memory in the same region, it can potentially read the previous tenant's leftover data.

### 3.2 Exploit methodology (completed — formal T4 experiment)

**Pre-registered experiment** (`experiments/t4-remanence/PREREGISTRATION.md`) was executed on AWS g4dn.xlarge (NVIDIA Tesla T4, Driver 580.178.04):

- A cryptographic pattern (64-byte blocks: `nonce | trial_id | position | nonce | sha256_prefix`) was written by the victim process to GPU VRAM.
- The probe process was launched separately after the victim exited (or was SIGKILL'd) and allocated fresh GPU memory, scanning it for the victim's pattern.
- Scanner controls validated: positive control (LR=1.0 on in-process buffer) and negative control (LR=0.0 on zeroed buffer) both passed.
- **Key finding — Intra-process control (`same_process_reuse`):** Proved conclusively that within the same CUDA context, `cuMemFree` + reallocate preserves 100% of written data (LR=1.000000). The exploit mechanism is real — CUDA does NOT scrub within a process context.
- **Key finding — Cross-process isolation:** Across all cross-process configurations (baseline, SIGKILL exit, probe-all-free-VRAM, concurrent-victim-alive), LR=0.000000 on the Tesla T4. The NVIDIA kernel module zeroes physical pages when a process exits before returning them to the free pool.
- **Pre-registered verdict:** `NO_LEAK_OBSERVED` (scoped to Driver 580.178.04, Kernel 6.8.0-1066-aws). The original fallback methodology (known pattern) was used exactly as planned and confirmed the mechanism, even though cross-process recovery was not observed on this driver/hardware.

> See `experiments/t4-remanence/COMPREHENSIVE_EXPERIMENT_RESULTS.md` for complete results, statistical analysis, and figures.

### 3.3 Mitigation design (Semester 2)

Chosen approach: **custom scheduler + Kubernetes admission controller**, combined. (Two alternative approaches were considered and explicitly rejected — see §3.4 below.)

Step-by-step flow:
1. A Kubernetes **admission controller** (a webhook that intercepts API requests before they're fully processed) watches for GPU pod termination/deletion events.
2. On termination, the controller **taints the node** (e.g., applies a label like `gpu-state=dirty:NoSchedule`), which prevents Kubernetes from scheduling any new GPU workload onto that node.
3. A **cleanup job** is automatically triggered, which calls `cudaMemset()` (the CUDA function for explicitly zeroing memory) to wipe the freed VRAM region.
4. Once the cleanup job completes successfully, the taint is removed — the node is marked "clean."
5. A **custom scheduler plugin** ensures new GPU pods are only ever placed onto nodes currently marked "clean."

### 3.4 Approaches considered and rejected

| Approach | Why rejected |
|---|---|
| Forking and modifying the NVIDIA device plugin itself (to wipe memory inside its `Allocate()` gRPC call) | Maintaining a modified fork of NVIDIA's own plugin is significant extra engineering risk and maintenance burden for a two-semester student project — the admission controller + scheduler approach achieves the same practical result without this risk. |
| Recommending NVIDIA MIG as the fix | MIG requires expensive datacenter-class GPUs (Ampere architecture and newer: A100/H100/H200) not available on budget hardware (T4, A10G, L4) — which is exactly the deployment scenario this project targets. Recommending "buy better hardware" isn't a practical fix for the target use case. |

### 3.5 Important caveat about MIG itself

Even NVIDIA's "gold standard" hardware isolation (MIG) is not perfectly airtight: a 2026 academic paper presented at USENIX Security ("Behind Bars") found that despite MIG's hardware partitioning design, cross-instance L2 cache interference can still occur via memory barriers. This is mentioned for completeness in the literature review but is **not** a mechanism this project reproduces or targets — it's included to show the broader research space still has open problems even at the high end.

---

## 4. Layer 2 — Agent/MCP Authorization Defense (Secondary Contribution, ~30% of effort)

### 4.1 The exact mechanism of the vulnerability

1. AI agents use the **Model Context Protocol (MCP)** to call external tools — databases, APIs, file systems, etc. — using JSON-RPC messages.
2. The official MCP specification leaves authentication implementation substantially up to the developer building each server (particularly for local/stdio-based servers); OAuth 2.1 support exists for remote HTTP-based servers, but real-world adoption is inconsistent.
3. Independent 2026 security scans of thousands of live MCP servers found that roughly **38–41% have no authentication at all**.
4. An attacker can exploit this via a **"confused deputy" attack**: a crafted input (prompt injection) manipulates the agent into using its own legitimate, valid permissions for an unauthorized purpose — e.g., tricking it into pulling confidential data and sending it externally.

### 4.2 Exploit methodology (Semester 1)

- Build a basic MCP proxy skeleton (FastAPI or Go) that logs and inspects JSON-RPC tool-call traffic between a test agent and a mock backend tool/database.
- Construct a realistic confused-deputy / prompt-injection test scenario and demonstrate that, with no enforcement in place, the agent can be tricked into making an unauthorized tool call.

### 4.3 Mitigation design (Semester 2)

- Extend the proxy into a full policy-enforcement gateway:
  - **RBAC scope validation:** every tool-call request is checked against a defined permission scope for that agent/tenant before being allowed through.
  - **Parameter validation:** tool-call arguments are inspected for suspicious or out-of-scope values.
  - **Anomaly detection:** the sequence of tool calls an agent makes is monitored for abnormal patterns that may indicate an in-progress confused-deputy attack.
- Re-run the Semester 1 exploit scenario against the protected proxy and confirm it is now blocked.

### 4.4 Honest scoping note

This layer intentionally builds on **established, existing architectural patterns** (similar in spirit to industry frameworks like NeMo Guardrails, MI9, and AgentSpec — see the Research document for details) rather than claiming to invent a new approach. It is the project's secondary (~30%) contribution, included to provide a complete, two-layer "Secure Multi-Tenant AI Inference Platform" story, not presented as the project's primary novel contribution.

---

## 5. Tech Stack

| Layer | Component | Technology |
|---|---|---|
| Infrastructure | Orchestration | Kubernetes via **k3s** (lightweight, single-binary distribution) |
| Infrastructure | Cloud hosting | AWS EC2, instance type **g4dn.xlarge** (NVIDIA T4 GPU) |
| Infrastructure | GPU sharing | NVIDIA device plugin configured for **time-slicing** (deliberately not MIG) |
| GPU Layer | Admission controller / scheduler | **Go** |
| GPU Layer | Memory operations | **CUDA / Python** (`cudaMemset`, `cudaMemsetAsync`) |
| GPU Layer | Inference workload | **vLLM**, running small quantized models (e.g., Qwen2.5-3B, Phi-3-mini) |
| Agent Layer | Interception proxy | **FastAPI** (Python) or **Go/Rust** |
| Agent Layer | Protocol | **JSON-RPC** (per the MCP specification) |
| Testing | Exploit scripts | **Python**, **CUDA** |
| Testing | Load/performance benchmarking | **Locust** |

---

## 6. Evaluation Methodology

Both layers are evaluated using the same three-step pattern:

1. **Baseline exploitation:** demonstrate the attack succeeds with no defense in place (leak data / execute unauthorized tool call).
2. **Mitigated re-test:** apply the defense, re-run the exact same attack, confirm it now fails.
3. **Performance cost measurement:** measure latency and overhead with the mitigation ON vs. OFF, to quantify the real-world cost of the security gained.

**Success criteria — Status as of October 2026:**

> **Note:** The GPU-layer experiment used the pre-registered methodology in `experiments/t4-remanence/PREREGISTRATION.md`. The performance benchmarking used `evaluation/benchmark_overhead.py`. The agent-layer validation was conducted against AgentDojo and InjecAgent external benchmarks.

- [x] **GPU exploit methodology demonstrated:** The intra-process `same_process_reuse` control trial confirmed LR=1.000000 — the exploit *mechanism* (CUDA does not scrub within a CUDA context) is real. Cross-process isolation yielded LR=0.000000 on the Tesla T4, confirming the driver zeros pages on process exit. Pre-registered verdict: `NO_LEAK_OBSERVED`.
- [x] **Mitigation validation:** The admission gate enforces verifiable sanitization (CPSI ≥ 0.40 → REQUIRE_SANITIZATION), confirmed via simulated control-flow verification (LR re-measured at 0.0 post-sanitization).
- [x] **Confused-deputy scenario succeeded against undefended proxy:** Agent test suite TC-003 through TC-007 confirmed cross-tenant and privilege-escalation calls succeeded before AADV enforcement.
- [x] **Same scenario blocked by defended proxy:** 10/10 correct decisions in Phase 2 Run 3; AgentDojo Full CPSI recall = 1.0 (6,775/6,775 attacks detected).
- [x] **Quantified overhead reported:** Mean Tenant Transition Setup Overhead (TTSO) = 0.0860 ms (P99 = 0.4494 ms) per `evaluation/benchmark_overhead.py`.
