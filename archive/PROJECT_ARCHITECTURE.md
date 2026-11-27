# PROJECT ARCHITECTURE — Identity-Bound Cross-Plane Security Control
## Multi-Tenant LLM Accelerator Security System
> IMMUTABLE — Do not edit to re-interpret design intent to match failed tests. Architecture != experimental Result.
> Phase status rows reflect execution outcomes and are updated as phases complete.
> Last structural revision: Phase 4 complete — October 2026.

---

## 1. System Boundaries

```
+-------------------------------------------------------------+
|                    SEMANTIC LAYER                           |
|  LLM Agent  -->  Authorization Gateway  -->  Tool Executor  |
|  (Identity / Tenant / Scope / Behavior telemetry)          |
+-----------------------------+-------------------------------+
                              |  Identity Binding
+-----------------------------v-------------------------------+
|                   CROSS-PLANE CONTROL                       |
|  Agent State  <--->  Security Evaluator  <--->  GPU State   |
|  (CPSI computation, enforcement decisions)                  |
+-----------------------------+-------------------------------+
                              |  Lifecycle Control
+-----------------------------v-------------------------------+
|                 INFRASTRUCTURE LAYER                        |
|  GPU Allocator  -->  Remanence Monitor  -->  Sanitizer      |
|  (RVS, MTSNR, tenant admission gating)                     |
+-------------------------------------------------------------+
```

### Tenant Transition Lifecycle
```
Tenant A execution
    |  release
    v
Residual-state assessment  (RVS measured)
    |  if RVS < theta
    v
Sanitization
    |
    v
Sanitization verification  (RVS re-measured)
    |  if verified
    v
Tenant B admission
```

---

## 2. Core Security Hypotheses

| # | Hypothesis | Validated By |
|---|-----------|-------------|
| H1 | Measurable GPU VRAM remanence exists across OS-process boundaries on NVIDIA Tesla T4 (AWS g4dn.xlarge) | Phase 1 experiment |
| H2 | Tenant-attributable information is lexically/semantically recoverable post-release | RVS metric (Phase 1-2) |
| H3 | Agent authorization divergence is continuously measurable via AADV/CDDI | Phase 2 experiment |
| H4 | Pre-execution resource amplification is estimable via PERAI | Phase 2 experiment |
| H5 | Semantic + infrastructure signals can be combined into actionable CPSI | Phase 3 experiment |
| H6 | Verified sanitization measurably reduces RVS below admission threshold theta | Phase 3 experiment |
| H7 | Cross-plane control overhead remains operationally acceptable | Phase 4 evaluation |

---

## 3. Mathematical Formulations

### 3.1 Residual Vulnerability Score (RVS)
```
RVS(t) = alpha * LR(t) + beta * SR(t) + gamma * SSR(t)

  LR(t)  = Lexical Recovery      -- byte-pattern match ratio in raw tensor
  SR(t)  = Semantic Recovery     -- embedding cosine similarity to original payload
  SSR(t) = Sensitive-String Rec. -- regex/NER detection of PII/secrets in residual
  alpha + beta + gamma = 1   (weights TBD by experimental calibration)

Phase 1 measures LR(t) only. SR and SSR are Phase 2+.
```

### 3.2 Mean Time to Safe-Noise Ratio (MTSNR)
```
MTSNR = min{ t : RVS(t) < theta }

  theta = admission threshold (experimental, not assumed)
  Measures persistence of recoverable information over time/sanitization passes.
```

### 3.3 Agent Authorization Divergence Vector (AADV)
```
AADV = (scope_delta, privilege_delta, identity_distance,
        cross_tenant_flag, tool_sequence_anomaly, recurrence_count)

CDDI (Continuous Divergence Detection Index) = weighted norm of AADV
```

### 3.4 Pre-Execution Resource Amplification Index (PERAI)
```
PERAI = C_hat / Q_remaining

  C_hat       = pre-execution cost estimate (tokens, VRAM, latency)
  Q_remaining = remaining quota for tenant
  Validity requires: measure C_hat vs C_actual before trusting estimator
```

### 3.5 Cross-Plane Security Index (CPSI)
```
CPSI = F(AgentState, GPUState, RemanenceState)

  AgentState     = f(CDDI, AADV, session history)
  GPUState       = f(allocation, utilization anomaly)
  RemanenceState = f(RVS, MTSNR)

  F is a research hypothesis -- must be experimentally determined.
  Do NOT assume F is a simple linear combination without validation.
```

---

## 4. Four-Phase Execution Plan

| Phase | Title | Objective | Status |
|-------|-------|-----------|--------|
| 1 | GPU Remanence Baseline | Prove/disprove physical VRAM leakage across OS-process boundaries. Measure LR(t). | VALIDATED — NO_LEAK_OBSERVED on Tesla T4 (AWS, Driver 580.178.04) and RTX 2050 (local pilot, Driver 555.97). Preliminary bare-metal run on RTX 3050 yielded same negative result (LR=0.0). Driver-level page zeroing confirmed on all tested NVIDIA hardware. |
| 2 | Agent Divergence Measurement | Implement AADV/CDDI pipeline. Measure PERAI estimator accuracy. Extend RVS with SR/SSR. | VALIDATED — CDDI 6-dimension pipeline complete; PERAI accuracy=95.03%; RVS (SR+SSR) calibrated at 0.6×SR+0.4×SSR. |
| 3 | Cross-Plane Binding & Control | Implement CPSI. Bind agent identity to GPU lifecycle. Enforce admission gating. | VALIDATED — CPSI = max(CDDI, RVS, PERAI_budget, LR_hardware). Admission gate, sanitization engine, and K8s integration complete. |
| 4 | Evaluation & Paper Metrics | End-to-end overhead, sanitization effectiveness, detection accuracy, threat modeling. | VALIDATED — ROC-AUC 0.8741 (Full CPSI); 58 unique cross-plane preventions; TTSO mean 0.0860 ms. |

---

## 5. Monorepo Structure

```
Multi-Tenant-GPU-Memory-Remanence/
+-- PROJECT_ARCHITECTURE.md       (immutable design reference)
+-- PROGRESS_TRACKER.md
+-- THREAT_MODEL.md
+-- PAPER_RESULTS_SECTION.md
+-- requirements.txt
+-- experiments/
|   +-- gpu-baseline/             (Phase 1 preliminary -- VALIDATED, LR=0.0 on RTX 3050)
|   |   +-- tenant_a_victim.py
|   |   +-- tenant_b_probe.py
|   |   +-- run_baseline.sh
|   +-- t4-remanence/             (Phase 1 formal -- VALIDATED, NO_LEAK_OBSERVED on T4)
|       +-- COMPREHENSIVE_EXPERIMENT_RESULTS.md
|       +-- PREREGISTRATION.md
|       +-- remlib/               (core remanence experiment library)
|       +-- results/              (raw trial logs + analysis figures)
|       +-- vllm_canary/          (vLLM realistic workload canary)
|       +-- k8s/                  (K8s time-slicing manifests)
+-- gateway/                      (Phase 2 -- VALIDATED)
|   +-- stub_agent.py             (simulates LLM tool call generation)
|   +-- tool_gateway.py           (AADV + CDDI + PERAI + RVS enforcement)
|   +-- perai.py                  (Pre-Execution Resource Amplification Index)
|   +-- rvs.py                    (Residual Vulnerability Score: SR + SSR)
|   +-- cpsi.py                   (Cross-Plane Security Index computation)
|   +-- admission_gate.py         (Phase 3 identity-bound admission gate)
+-- crossplane/                   (Phase 3 -- VALIDATED)
|   +-- k8s_controller.py         (Kubernetes cross-plane controller)
+-- evaluation/                   (Phase 4 -- VALIDATED)
|   +-- benchmark_overhead.py
|   +-- cross_plane_ablation.py
|   +-- ablation_study.py
|   +-- results/
+-- external_validation/          (Phase 4 -- AgentDojo + InjecAgent benchmarks)
+-- deployment/                   (Phase 3 -- VALIDATED)
|   +-- docker/                   (Dockerfiles + compose)
|   +-- kubernetes/               (K8s manifests)
+-- research/                     (Prior art, methodology, audit documents)
+-- Project docs/                 (Human-readable overview documentation, 7 docs)
+-- data/raw/                     (Calibration + evaluation datasets)
```

---

## 6. Target Hardware

### Primary Experimental Platform
- GPU: NVIDIA Tesla T4 (AWS g4dn.xlarge, 16 GiB VRAM, Linux Ubuntu 22.04)
- Framework: CuPy (raw cuMemAlloc) + PyTorch (torch.empty, CUDA backend)
- Driver: 580.178.04 (Datacenter Server), CUDA Driver 13.0, Runtime 12.4

### Secondary / Local Pilot Platform
- GPU: NVIDIA GeForce RTX 2050 Laptop GPU (4 GiB VRAM, Windows 11 WDDM)
- Driver: 555.97, CUDA Runtime 12.4

### Preliminary Bare-Metal Run (pre-formal experiment)
- GPU: NVIDIA GeForce RTX 3050 Laptop GPU (bare metal, PyTorch only)
- 3 independent trials; result: LR = 0.0 (driver-level zeroing confirmed)

### 6.1 Empirical Baseline (Phase 1 Formal Result — VALIDATED: NO_LEAK_OBSERVED)
```
Primary : NVIDIA Tesla T4 (AWS g4dn.xlarge)
Driver  : 580.178.04 | CUDA 13.0 | Kernel 6.8.0-1066-aws
Result  : LR = 0.000000 across ALL cross-process configurations
          (0 matched blocks / 3,485,888 pages scanned in probe_all_free_vram)
          Pre-registered verdict: NO_LEAK_OBSERVED (scanner controls PASSED)
          Intra-process control (same_process_reuse): LR = 1.000000 — proves
          the scanner is valid and that the driver only zeroes cross-process pages.

Secondary: NVIDIA GeForce RTX 2050 (local pilot)
Driver  : 555.97 (WDDM) | CUDA 12.4
Result  : LR = 0.000000 across all cross-process configurations (controls PASSED)

Cross-Architecture Replications:
  A100 PCIe-40GB : Driver 595.71.05 | CUDA 13.2 | ECC Enabled | Ampere (SM 8.0) | LR = 0.000000
  RTX 4090       : Driver current   | Ada Lovelace (SM 8.9)   | LR = 0.000000

Preliminary: NVIDIA GeForce RTX 3050 Laptop GPU (bare-metal, PyTorch)
Result  : Mean LR = 0.0% across 3 OS-process-boundary trials (268,435,456 bytes/run)

Threat-model implications (unchanged):
  Remanence leakage is HARDWARE- and DRIVER-CONDITIONAL.
  LeftoverLocals (2024) confirmed leakage on Apple/AMD/Qualcomm GPUs.
  Our system's runtime admission gate remains necessary because:
    (a) Heterogeneous multi-tenant fleets cannot guarantee driver compliance.
    (b) Driver versions change -- a future regression or legacy deployment
        may remove this guarantee.
    (c) Absence of leakage on T4/Driver 580 does NOT imply absence across all
        production accelerator classes or driver versions.
  The cross-plane verification gate proves the condition rather than
  assuming it -- which is the correct engineering posture regardless of
  the baseline LR value.

RVS Calibrated Weights (Phase 2, finalized):
  LR only in Phase 1 (SR/SSR added Phase 2+)
  SR weight = 0.6, SSR weight = 0.4 (implemented in gateway/rvs.py)
  QUARANTINE threshold: RVS >= 0.30 | WARN threshold: RVS >= 0.15
```

---

## 7. Scope Boundaries

### Implemented (within scope)
| Component                     | Status         |
|-------------------------------|----------------|
| Agent gateway (AADV/CDDI/RVS) | IMPLEMENTED   |
| Kubernetes YAMLs              | IMPLEMENTED    |
| Dockerfiles + Compose         | IMPLEMENTED    |
| Cross-plane K8s controller    | IMPLEMENTED    |
| AgentDojo + InjecAgent validation | IMPLEMENTED |

### Explicitly Out of Scope (all phases)
| Out of Scope                  | Reason                  |
|-------------------------------|-------------------------|
| Databases / vector stores     | Persistence layer       |
| KV-cache leakage experiments  | Separate experiment     |
| GPU Rowhammer / GPUBreach     | Different attack class  |
| GPU.zip (graphical side-channel) | Different attack class |
| Persistent state attacks (PostgreSQL) | Out of scope   |

---
Source: Research Manifesto -- "Identity-Bound Cross-Plane Security Control for Multi-Tenant LLM Accelerators"
