# PROJECT BRIEFING: Multi-Tenant GPU Memory Remanence & AI Isolation Study

> **Context Switch & Handover Document**  
> **Target Audience:** Incoming Autonomous Coding Agent / LLM Engineer  
> **Repository:** `Multi-Tenant-GPU-Memory-Remanence`  
> **Workspace Root:** `d:\Multi-Tenant-GPU-Memory-Remanence`  
> **Date:** November 2026 (Updated post-T4 Matrix & Allocator validation)

---

## 1. Executive Summary & Project Purpose

This project is an empirical security study investigating **GPU memory isolation boundaries** and **multi-tenant AI safety**. 

Historically, the project began with a hypothesis: *that Kubernetes multi-tenant clusters leak VRAM across pods upon container teardown, requiring a Kubernetes admission-controller scrubber.*

**The Empirical Reality Disproved the Original Premise:**
Rigorous experimentation on modern NVIDIA hardware (Tesla T4 on AWS EC2, driver `595.91.07`, Linux 6.8 AWS kernel, and RTX 2050 on Windows WDDM, driver `555.97`) showed that **cross-process memory is zeroed by the NVIDIA kernel driver and hardware MMU across 480 valid cross-process trials (0 leaks, pooled upper bound $\le 3.3\%$)**.

However, the study uncovered that **inside a single process** (such as modern multi-tenant inference servers packing multiple users into one vLLM, TensorRT-LLM, or PyTorch process), **PyTorch's caching allocator retains 100% of freed tenant data ($LR = 1.000$)** and hands unscrubbed buffers to subsequent tenants.

### The Adopted Strategic Thesis (Option C: The Isolation Boundary Study)
We have pivoted the project from "building a redundant Kubernetes pod scrubber" to an **Isolation-Boundary Study with an Agent-Plane Security Gateway**:
1. **Layer 1 (GPU Memory Boundary):**
   * *Across processes / pods:* Isolation holds robustly by driver design.
   * *Within a shared process:* Allocator-level memory retention fails completely (100% stale pattern recovery).
   * *Decision Gate (Task 4 Part B):* In shared inference runtimes (vLLM / HuggingFace KV-cache), can Tenant B actually read Tenant A's stale positions through attention masks or tensor outputs?
2. **Layer 2 (Agent Security Gateway):**
   * The MCP / Tool-Call Security Gateway (`gateway/`) providing Dual-Defense (AADV + CDDI) against indirect prompt injection and unauthorized tool execution.

---

## 2. Repository Architecture & Layout

```
d:\Multi-Tenant-GPU-Memory-Remanence\
├── experiments/
│   └── t4-remanence/                    # Core GPU Remanence experimental harness
│       ├── remlib/                      # Core cryptographic pattern generator & scanner
│       │   ├── pattern.py               # 64-byte structured SHA-256 pattern block generator
│       │   ├── scanner.py               # Memory scanner (exact match, LR, entropy, nonzero)
│       │   └── allocator.py             # CuPy / PyTorch CUDA memory allocator wrapper
│       ├── victim.py                    # Victim script (allocates, writes pattern, syncs)
│       ├── probe.py                     # Probe script (allocates remaining/fixed VRAM, scans)
│       ├── run_matrix.py                # Pre-registered cross-process experiment matrix orchestrator
│       ├── task4_allocator_multitenant.py # In-process PyTorch multi-tenant caching allocator test
│       ├── run_mps_trials.py            # CUDA Multi-Process Service (MPS) harness
│       ├── validate_scanner.py          # Ground-truth sensitivity & false-positive scanner validator
│       ├── env_capture.py               # Captures hardware, driver, CUDA, kernel, OS manifest
│       ├── analyze.py                   # Statistical engine (Wilson 95% CI, Rule-of-Three, figures)
│       ├── PREREGISTRATION.md           # Original pre-registered methodology & verdict thresholds
│       ├── PREREGISTRATION_AMENDMENT.md # Amendment 001 (sentinel handshake, free VRAM telemetry)
│       ├── PREREGISTRATION_AMENDMENT_002.md # Amendment 002 (weak evidence vs. guaranteed overlap)
│       ├── REPORT.md                    # Primary scientific report (Task 6 rewrite)
│       ├── COMPREHENSIVE_EXPERIMENT_RESULTS.md # Detailed metrics & traceability audit
│       ├── results/
│       │   ├── raw/                     # Active raw JSON & JSONL execution logs
│       │   └── pilot_v1/                # Archived original pilot data (superseded)
│       └── figures/                     # Publication figures & aggregated_stats.json
├── gateway/                             # Layer 2: MCP Tool-Call Security Gateway (AADV / CDDI)
├── evaluation/                          # Gateway evaluation scripts, benchmarks, calibration
├── Project docs/                        # Formal capstone milestone documentation (Docs 01–07)
├── README.md                            # High-level repo summary
├── THREAT_MODEL.md                      # Security trust boundaries
└── archive/                             # Superseded CPSI-era material (see archive/README.md)
```

---

## 3. Current State of the Experiments

| Experiment / Task | Total Trials | Valid | Status | Empirical Finding |
|---|---|---|---|---|
| **Pre-Matrix Validation** | 3 controls | 3 | **PASS** | 100% pattern recovery, 1% planted recovered, 0% FP on zeroed buffer. |
| **Cross-Process Matrix (Task 3)** | 510 scheduled | 420 cross + 30 control | **COMPLETED** | **0 bytes leaked across 480 cross-process trials (420 October, 60 November rerun).** Pooled guaranteed-overlap bound $\le 3.3\%$. |
| **Intra-Process Control (`same_process_reuse`)** | 30 | 30 | **CONFIRMED** | 16,777,216 exact match blocks ($LR = 1.000$) recovered every trial. |
| **Timed-Out Configs (`size_85pct`, `alloc_fragmented`)** | 60 + 60 | 0 + 60 | **NO_LEAK_OBSERVED (weak, rerun)** | Oct: 300 s timeouts. Nov rerun after the generator fix (driver 595.112.07): 30/30 valid each, 0 matches. |
| **Post-Matrix Validation** | 3 controls | 3 | **PASS** | Re-verified scanner sensitivity post-run. |
| **In-Process Allocator Multi-Tenancy (Task 4A)** | 180 | 180 | **COMPLETED** | **100% data recovered ($LR = 1.000$)** under same-size, smaller-size, and LIFO ordering. |
| **CUDA MPS Matrix (Task 5)** | 90 | 90 | **NO_LEAK_OBSERVED (rerun)** | Nov 2026, driver 595.112.07, sequential clients: 0 matches (Amendment 004). October attempt (5 trials) withdrawn. |
| **In-Process HuggingFace Serving Loop (Task 4B)** | 300 | 300 | **LEAK (co-resident code); FIXED** | Plugin read prior tenant's prompt as text 30/30 (also after `empty_cache()`); TenantIsolation 0/30; normal output unaffected. |

---

## 4. Hardware Discrepancy Resolved
* **Local Laptop GPU:** Explicitly queried via `nvidia-smi` and confirmed as an **NVIDIA GeForce RTX 2050** (Laptop GPU, 4,096 MiB VRAM, Driver `555.97`, WDDM). Any mention of RTX 3050 in older documentation is a typographical error.
* **Cloud GPU:** AWS EC2 `g4dn.xlarge` instance: **NVIDIA Tesla T4** (15,360 MiB VRAM, Driver `595.91.07`, Linux 6.8 AWS kernel). Instance was cleanly terminated to eliminate cloud costs.

---

## 5. Next Critical Milestones for Incoming Agent
Status as of 2026-11-26 (see `HANDOVER_INDEX.md` §3a):

1. ~~Fix pattern generator~~: **done** (Amendment 003; vectorised and byte-identical, not seed tiling). The rerun of `size_85pct_vram` and `alloc_fragmented` (n = 30, Tesla T4) is also **done**: 0 matches.
2. ~~Task 4 Part B~~: **done** on the RTX 2050 (HuggingFace, Qwen2.5-0.5B), with the `TenantIsolation` fix and its overhead measured (`experiments/inprocess_isolation/`).
3. ~~Align Project Docs 01–07~~: **done**, plus README and THREAT_MODEL. Superseded files moved to `archive/`; SRS re-specified 2026-11-27.
4. ~~Gateway evaluation circularity~~: **audited**; leaked metrics withdrawn; label-blind AgentDojo evaluation added (`evaluation/EVALUATION_VALIDITY_AUDIT.md`).
5. ~~CUDA MPS~~: **rerun and completed** 2026-11-27 (90/90 valid, 0 matches; Amendment 004).
