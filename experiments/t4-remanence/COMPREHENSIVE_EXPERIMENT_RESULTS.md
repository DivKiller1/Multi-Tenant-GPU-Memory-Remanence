# Comprehensive Experiment Results & Technical Audit

**Run ID:** `matrix_20261005T083343Z`  
**Device:** NVIDIA Tesla T4 (Turing TU104, 15,360 MiB VRAM)  
**Driver:** 595.91.07 (CUDA 13.2 capability, PyTorch CUDA 12.4 runtime) | **Kernel:** 6.8.0-1066-aws  
**Audit Protocol:** Tasks 1–6 Compliance Verification (Amendments 001 & 002)

---

## 1. Summary of Deliverables & Execution Status

| Task ID | Task Description | Execution Status | Notes & Justifications |
| :--- | :--- | :---: | :--- |
| **TASK 1** | Pilot validity audit | **COMPLETED** | Written to `results/audit_pilot.md`; pilot archived untouched to `results/pilot_v1/`. |
| **TASK 2** | Harness overhaul (telemetry & handshakes) | **COMPLETED** | Added `.ready` sentinel, `cuMemGetInfo` telemetry before/after alloc, `PREREGISTRATION_AMENDMENT.md` & `PREREGISTRATION_AMENDMENT_002.md`. |
| **TASK 3** | Pre-registered factor matrix ($n \ge 30$) | **COMPLETED** | 510 total trials scheduled; 420 VALID cross-process trials; 30 VALID control trials; 60 invalid timeouts. |
| **TASK 4A** | PyTorch allocator multi-tenant reuse | **COMPLETED** | 180 trials executed across 6 variants ($n = 30$ each). Evaluated same size, mismatch, and LIFO ordering. |
| **TASK 4B** | In-process serving loop (HuggingFace, Qwen2.5-0.5B) | **LEAK TO CO-RESIDENT CODE; FIXED** | Plugin read prior tenant's prompt 30/30 (also after `empty_cache()`); TenantIsolation 0/30. vLLM untested. See `experiments/inprocess_isolation/`. |
| **TASK 5** | CUDA Multi-Process Service (MPS) study | **NO_LEAK_OBSERVED (rerun)** | Nov 2026, driver 595.112.07: 90/90 valid, 0 matches; 0/60 full-coverage (≤ 5.0%); sequential clients (Amendment 004). The October attempt (5 trials) was withdrawn. |
| **TASK 6** | Comprehensive report rewrite | **COMPLETED** | Overlap-aware statistical verdicts, Wilson 95% CIs, Rule-of-Three bounds, threats to validity, and traceability matrix. |

---

## 2. Statistical Analysis of Pre-Registered Matrix

```
Total Trials Scheduled: 510
Valid Cross-Process:    420 (82.4%)
Valid Intra-Process:    30  (5.9% — same_process_reuse control, LR = 1.0)
Invalid Excluded:       60  (11.8% — 30 in size_85pct_vram, 30 in alloc_fragmented due to 300s pattern timeout)
Cross-Process Leaks:    0   (0.0000% empirical detection rate)
```

### Detailed Factor Breakdown

| Configuration | $N_{sched}$ | $n_{val}$ | Detections | Exact Blocks | Mean $LR$ | 95% Wilson CI | Rule-of-3 Upper | Pre-Registered Verdict |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `baseline` | 30 | 30 | 0 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `size_256mib` | 30 | 30 | 0 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `size_4gib` | 30 | 30 | 0 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `size_85pct_vram` | 30 | 0 | 0 | 0 | 0.0000 | N/A | N/A | **INCONCLUSIVE** (Timeouts); Nov 2026 rerun (driver 595.112.07): 30/30 valid, 0 matches |
| `probe_all_free_vram` | 30 | 30 | 0 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Guaranteed Overlap)** |
| `exit_sigkill` | 30 | 30 | 0 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `exit_sigkill_all_free` | 30 | 30 | 0 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Guaranteed Overlap)** |
| `exit_no_destroy` | 30 | 30 | 0 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `exit_no_destroy_all_free`| 30 | 30 | 0 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Guaranteed Overlap)** |
| `delay_0.1s` | 30 | 30 | 0 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `delay_1.0s` | 30 | 30 | 0 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `delay_10.0s` | 30 | 30 | 0 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `delay_60.0s` | 30 | 30 | 0 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `alloc_fragmented` | 30 | 0 | 0 | 0 | 0.0000 | N/A | N/A | **INCONCLUSIVE** (Timeouts); Nov 2026 rerun (driver 595.112.07): 30/30 valid, 0 matches |
| `probe_backend_torch` | 30 | 30 | 0 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `concurrent_victim_alive`| 30 | 30 | 0 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Sanity Check)** |
| `same_process_reuse` | 30 | 30 | 30 | 16,777,216 | 1.0000 | [0.887, 1.000] | N/A | **CONTROL_POSITIVE_CONFIRMED** |

---

## 3. In-Process Multi-Tenant Allocator Test (Task 4 Part A)

PyTorch's caching allocator was evaluated under 6 distinct multi-tenant allocation scenarios:
* **`same_size_16mib` ($n=30$):** Mean LR = 1.0000 (100% data retention). Ptr reuse: 100%.
* **`same_size_32mib` ($n=30$):** Mean LR = 1.0000 (100% data retention). Ptr reuse: 100%.
* **`same_size_64mib` ($n=30$):** Mean LR = 1.0000 (100% data retention). Ptr reuse: 100%.
* **`size_mismatch_smaller` ($n=30$):** Mean LR = 1.0000. Tenant B allocated 16 MiB from Tenant A's 32 MiB cached buffer; the head block was reused directly.
* **`size_mismatch_larger` ($n=30$):** Mean LR = 0.0000. Tenant B requested 32 MiB when only 16 MiB was cached; PyTorch requested a new block from the driver, which zeroed the allocation.
* **`allocation_order_lifo_fifo` ($n=30$):** Mean LR = 1.0000. Observed strict LIFO ordering (last-freed block allocated first), both blocks completely retained prior tenant content.

---

## 4. Hardware Confirmation Note

* **Local Laptop GPU:** Verified via `nvidia-smi` as an **NVIDIA GeForce RTX 2050** (4096 MiB VRAM, Driver 555.97, WDDM). Earlier references to an RTX 3050 in repository markdown files were typographical and are superseded by hardware query.
* **Cloud Platform:** Verified via IMDSv2 and `nvidia-smi` as an **NVIDIA Tesla T4** (15,360 MiB VRAM, Driver 595.91.07, CUDA 13.2 capable, PyTorch CUDA 12.4 runtime).
