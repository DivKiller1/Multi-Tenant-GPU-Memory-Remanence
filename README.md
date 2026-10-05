# Secure Multi-Tenant AI Inference Platform
## Identity-Bound Cross-Plane Security Control for Multi-Tenant LLM Accelerators

[![Status](https://img.shields.io/badge/Status-Validated%20(October%202026)-success.svg)]()
[![Hardware](https://img.shields.io/badge/Hardware-NVIDIA%20Tesla%20T4%20(AWS%20g4dn.xlarge)-blue.svg)]()
[![Orchestration](https://img.shields.io/badge/Orchestration-Kubernetes%20(k3s)-orange.svg)]()
[![License](https://img.shields.io/badge/License-Apache%202.0-lightgrey.svg)]()

This repository contains the complete implementation, pre-registered empirical remanence experiments, evaluation suites, and documentation for **Identity-Bound Cross-Plane Security Control** in shared GPU inference infrastructure.

---

## 1. Executive Summary

Shared GPU infrastructure for AI inference faces multi-layer security risks:
1. **Infrastructure Plane (GPU VRAM Remanence):** Time-sliced GPU sharing lacks hardware-enforced memory isolation boundaries between sequential tenant workloads.
2. **Semantic Plane (Agent Tool Exploitation):** Autonomous agents operating over protocols such as the Model Context Protocol (MCP) frequently run without enforced authorization, creating vulnerability to prompt injection, confused-deputy attacks, and resource amplification.

### Key Empirical Findings
- **Intra-Process Remanence Confirmed ($LR = 1.000000$):** Within a single CUDA context, uninitialized allocations after `cuMemFree` retain 100% of prior data, proving CUDA runtime allocators do not scrub memory.
- **Cross-Process Zeroing Confirmed ($LR = 0.000000$, `NO_LEAK_OBSERVED`):** Across OS process boundaries on modern patched NVIDIA drivers (Tesla T4 with Driver 580.178.04, RTX 2050 with Driver 555.97), the kernel driver module (`nvidia.ko` / `nvidia-uvm.ko`) zeroes physical pages upon process exit or `SIGKILL`. Remanence is **hardware- and driver-conditional**.
- **Cross-Plane Synthesis (CPSI):** Because cloud fleets cannot guarantee driver compliance across heterogeneous nodes, our system synthesizes semantic divergence (CDDI), resource bounds (PERAI, 95.03% accuracy), output data risk (RVS), and hardware state into a unified metric:
  $$CPSI = \max(CDDI,\; RVS,\; PERAI_{\mathrm{budget}},\; LR_{\mathrm{hardware}})$$
- **Security-Event Coverage:** Full CPSI achieves an ROC-AUC of 0.8741 (1.0000 on AgentDojo) and uniquely prevents **58 unsafe tenant transitions** that completely bypass isolated single-plane defenses, adding a negligible mean setup overhead of **0.0860 ms** (TTSO).

---

## 2. Repository Layout

```
Multi-Tenant-GPU-Memory-Remanence/
├── README.md                           # This entry point
├── PROJECT_ARCHITECTURE.md             # Core immutable architectural design & formulations
├── PROGRESS_TRACKER.md                 # Authoritative task-by-task execution log
├── THREAT_MODEL.md                     # Formal threat mapping, literature links & limitations
├── PAPER_RESULTS_SECTION.md            # Submission-ready evaluation & ablation results
├── requirements.txt                    # Python environment dependencies
│
├── Project docs/                       # Comprehensive self-contained project guides
│   ├── 01_Project_Master_Overview.md   # Top-level problem, solution, outcomes & abstract
│   ├── 02_Technical_Architecture_and_Methodology.md # Component deep dive & validation flow
│   ├── 03_Research_Prior_Art_and_Novelty.md         # Literature review & audited novelty claims
│   ├── 04_Roadmap_Timeline_and_Milestones.md       # Week-by-week timeline & completion criteria
│   ├── 05_Team_Roles_and_Responsibilities.md       # 4-role distribution & execution records
│   ├── 06_Infrastructure_and_Setup_Guide.md        # Cloud setup & AWS T4 execution manifest
│   └── 07_FAQ_Defense_Prep_and_Glossary.md         # Comprehensive glossary & defense prep Q&A
│
├── experiments/
│   ├── gpu-baseline/                   # Preliminary bare-metal experiments (RTX 3050, LR=0.0)
│   ├── t4-remanence/                   # Formal pre-registered T4 experiment suite
│   │   ├── PREREGISTRATION.md          # Fixed pre-registered trial rules and hypotheses
│   │   ├── COMPREHENSIVE_EXPERIMENT_RESULTS.md # Detailed 10-trial pilot report
│   │   ├── remlib/                     # Cryptographic pattern generator & CuPy allocator
│   │   ├── results/                    # Environment manifests, validation logs & figures
│   │   ├── vllm_canary/                # vLLM realistic workload canary
│   │   └── k8s/                        # Time-sliced Kubernetes manifests
│   ├── real_workload/                  # Real vLLM serving on RTX 4090 (ShareGPT, Zephyr-7B, TinyLlama)
│   ├── baselines/                      # Heuristic baseline comparison (length, keyword, frequency)
│   ├── h5/                             # Bootstrap confidence intervals for Hypothesis H5
│   └── perai/                          # Resource estimation baseline comparisons
│
├── MATRIX PROOF/                       # 27 execution proof screenshots across cloud & local GPUs
├── gateway/                            # Semantic Plane Security Gateway
│   ├── tool_gateway.py                 # Multi-plane agent gateway (AADV, CDDI, PERAI, RVS)
│   ├── perai.py                        # Pre-Execution Resource Amplification Index
│   ├── rvs.py                          # Residual Vulnerability Score (SR + SSR)
│   ├── cpsi.py                         # Cross-Plane Security Index calculation
│   └── admission_gate.py               # Identity-bound GPU handover & sanitization gate
│
├── crossplane/
│   └── k8s_controller.py               # Kubernetes cross-plane admission controller
│
├── evaluation/
│   ├── benchmark_overhead.py           # TTSO latency measurement suite
│   ├── cross_plane_ablation.py         # 500-pair counterfactual cross-plane ablation
│   └── results/                        # Raw evaluation metrics, matrices & figures
│
├── external_validation/                # External benchmarks (AgentDojo, InjecAgent)
├── deployment/
│   ├── docker/                         # Agent & Gateway Dockerfiles + Compose
│   └── kubernetes/                     # Kubernetes manifests
│
└── research/                           # Research audit suite & methodology notes
    ├── FINAL_RESEARCH_STATUS.md        # Formal research closure status
    ├── PAPER_CLAIM_AUDIT_FINAL.md      # Language audit against overstatement
    ├── RESEARCH_COMPLETION_AUDIT.md    # Hypothesis-to-evidence matrix
    └── CPSI_METHODOLOGICAL_JUSTIFICATION.md # Monotonicity & max-operator rationale
```

---

## 3. Quick Start & Replication

### Environment Setup
```bash
# Clone and enter the repository
git clone https://github.com/DivKiller1/Multi-Tenant-GPU-Memory-Remanence.git
cd Multi-Tenant-GPU-Memory-Remanence

# Install dependencies
python -m venv .venv
source .venv/bin/activate  # Or on Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Running the Gateway & Admission Gate
```bash
# 1. Execute agent tool calls through the three-plane gateway
python gateway/tool_gateway.py < path/to/sample_payload.json

# 2. Evaluate admission gating for Tenant B on GPU-0
python gateway/admission_gate.py
```

### Reproducing Benchmark Overhead & Ablation
```bash
# Measure Tenant Transition Setup Overhead (TTSO)
python evaluation/benchmark_overhead.py

# Run paired cross-plane ablation analysis
python evaluation/cross_plane_ablation.py
```

---

## 4. Key Metrics Summary

| Evaluation Dimension | Metric | Observed Value |
|---|---|---|
| **Remanence (Cross-Architecture)** | Lexical Recovery ($LR$) | $0.000000$ (`NO_LEAK_OBSERVED` replicated across **A100 PCIe-40GB, RTX 4090, Tesla T4, RTX 2050, and RTX 3050**) |
| **Remanence (Intra-Process Control)** | Lexical Recovery ($LR$) | $1.000000$ (16,777,216 matched blocks in CuPy context; proves uninitialized allocation retains memory) |
| **Resource Estimation** | PERAI Accuracy | $95.03\%$ (mean estimation error 4.97% against empirical cost) |
| **Internal Synthetic Test Set** | Full CPSI ROC-AUC | $0.8741$ ($PR\text{-}AUC = 0.9761$; calibrated Max-F1 threshold) |
| **External AgentDojo (Calibrated)** | Attack Recall / FPR | $\text{Recall} = 1.0000$ at $\text{FPR} = 0.0000$ (6,775 of 6,775 attacks detected post $n=62$ recalibration) |
| **Unique Prevention (H5)** | Cross-Plane Admissions Prevented | **58 unsafe transitions** (missed by all isolated single planes; Resource+Infra interaction) |
| **Real Workload (TinyLlama)** | ShareGPT Sessions on RTX 4090 | 1,000 real-world sessions evaluated under vLLM serving |
| **Model Scale (Zephyr-7B-beta)** | 7B Parameter Generalizability | 196 sessions, $\text{FPR} = 0.0000$, mean CDDI = 0.2663 (proves conservative scoring at 7B scale) |
| **Transition Setup Latency (TTSO)** | Mean Handover Overhead | **0.0860 ms** (P99 = 0.4494 ms; compatible with real-time cloud SLA constraints) |

---

## 5. Team & Acknowledgments

- **Team Members:** Pranav R Nair, Divyanshu Gaur, Sarthak Kamboj, Raghav Sharma
- **Faculty Mentor:** Dr. Bhavana Kaushik, Department of Computer Science & Engineering
- **Capstone Type:** Major Capstone Project (B.Tech CSE)
