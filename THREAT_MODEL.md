# Threat Model: Multi-Tenant LLM Accelerators

This document formally maps the Identity-Bound Cross-Plane Security Control architecture to the existing threat literature and explicitly outlines the limitations of the evaluation.

## 1. Hardware Remanence & Data Exfiltration
**Reference Literature**: *LeftoverLocals (2024)*

LeftoverLocals demonstrated that VRAM structures on specific consumer GPUs (Apple, AMD, Qualcomm) could be read by a secondary process if the memory was not securely zeroed by the driver upon context switch.

**Our Architecture's Stance:**
Phase 1 formal pre-registered empirical testing on an **NVIDIA Tesla T4** (AWS g4dn.xlarge, Driver 580.178.04) and a secondary local pilot on an NVIDIA GeForce RTX 2050 demonstrated a Lexical Recovery (LR) rate of 0.0% across all cross-process configurations (pre-registered verdict: `NO_LEAK_OBSERVED`), confirming that patched NVIDIA drivers perform cross-process page-zeroing at the kernel module level (`nvidia.ko` / `nvidia-uvm.ko`). An earlier preliminary run on a bare-metal NVIDIA RTX 3050 Laptop GPU produced the same result. However, because hardware architectures and driver versions are heterogeneous across cloud providers, our architecture **does not assume** this protection.

The Admission Gate (Phase 3) enforces a *Verifiable Sanitization* pass whenever the prior tenant's behavioural anomaly (CPSI) breaches the required threshold, effectively treating the driver-level threat as conditional and neutralizing it dynamically.

The absence of remanence on tested NVIDIA hardware does not diminish the architectural motivation for CPSI's hardware-state plane. First, cloud GPU fleets are heterogeneous: AWS, GCP and Azure all offer AMD Instinct and, increasingly, Apple Silicon inference endpoints where LeftoverLocals confirmed remanence. Second, CPSI's defense-in-depth design means behavioral detection (CDDI, RVS) operates independently of hardware state — the system remains effective even when hardware sanitization is present, and adds a critical layer when it is absent.

## 2. Prompt-Driven Privilege Escalation
**Reference Literature**: *InjecAgent (2023)*

InjecAgent highlights how LLMs can be tricked via prompt injection into executing malicious API/tool calls that the underlying user did not authorize.

**Our Architecture's Stance:**
The Phase 2 Agent Divergence (CDDI) engine mitigates this by enforcing strict identity bounds at the API gateway layer:
- $D_{scope}$: Binary tracking of cross-tenant namespace requests.
- $D_{privilege}$: Ordinal normalization of requested action against granted token.
- $D_{identity}$: Cross-tenant target isolation.

By binding the agent's identity to the API payload, we strip the LLM's autonomy to pivot across scopes, limiting attacks to the tenant's own isolated environment.

## 3. Resource Amplification & Denial of Service
**Reference Literature**: *ScopeGate (2024)*

Resource exhaustion attacks via malformed prompts can tie up expensive GPU resources (e.g., generating infinite loops or excessive context window queries).

**Our Architecture's Stance:**
The Pre-Execution Resource Anomaly Index (PERAI) tracks the predicted compute cost ($\hat{C}$) against empirical actuals ($C_{actual}$). It enforces both a strict per-call limit and a rolling session budget. In Phase 2 trials, PERAI maintained a 95.03% estimation accuracy.

---

## 4. Limitations and External Validity

The following strict limitations govern the interpretation of this project's empirical results:

### Hardware Limitation
The formal pre-registered physical remanence experiment was performed on an **NVIDIA Tesla T4** (AWS g4dn.xlarge, Driver 580.178.04, Linux Kernel 6.8.0-1066-aws), with a secondary local pilot on an NVIDIA GeForce RTX 2050 (Driver 555.97, WDDM). An earlier preliminary run on a bare-metal NVIDIA GeForce RTX 3050 Laptop GPU also yielded zero Lexical Recovery. All three configurations produced `NO_LEAK_OBSERVED` (LR = 0.000000 on all cross-process configurations).

### GPU-Family and Driver Limitation
The remanence results obtained on the Tesla T4 (Driver 580.178.04) and RTX 2050 (Driver 555.97) do not generalize to all accelerators. Remanence behavior heavily depends on specific driver behavior, firmware versions, and architectural isolation configurations. Results are scoped explicitly to the tested hardware-driver-kernel combinations documented in `experiments/t4-remanence/COMPREHENSIVE_EXPERIMENT_RESULTS.md`.

### Simulated-Control Limitation
Because physical remanence on the evaluation hardware was identically zero, the effectiveness of the *sanitization* routines (e.g., VRAM flushing) in Phase 3 is evaluated via simulated control-flow verification logic, rather than a secondary physical recovery demonstration.

### Synthetic-Data Limitation
The internal cross-plane evaluation relies on synthetic dataset generation (1,500 continuous evaluation cases, 500 tenant-transition cases). These results provide evidence of continuous discrimination boundaries but do not establish or predict production incident rates.

### Benchmark Limitation
AgentDojo and InjecAgent provide valuable external stress testing, but these public benchmarks do not cover the entire multidimensional deployment space. Furthermore, metrics on these benchmarks do not guarantee identical outcomes on differing populations.

### Model Dependence
Agent behavioral trajectories and tool-call sequences depend inherently on the underlying foundation model and its specific inference configuration.

### Observability Limitation
External benchmark environments (such as remote AgentDojo executions) may not expose all infrastructure telemetry required by Full CPSI (e.g., GPU remanence). In such cases, infrastructure components are explicitly tagged as non-observable.

### Security-Boundary Limitation
The architecture assumes that the core orchestrator, container execution runtime, and the API gateway itself remain fundamentally uncompromised. Root-level breaches of the host hypervisor bypass this tenant-level enforcement.

### Non-Goals
This project explicitly excludes:
- KV-cache leakage replication and defenses.
- Persistent state attacks via PostgreSQL/vector-store mechanisms.
- Hardware-level side channels such as GPUBreach or Rowhammer replication.
