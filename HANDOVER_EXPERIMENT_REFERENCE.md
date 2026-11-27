# EXPERIMENT MATRIX & EMPIRICAL EVIDENCE REFERENCE

> **Document:** `HANDOVER_EXPERIMENT_REFERENCE.md`  
> **Purpose:** Detailed catalog of all executed configurations, statistical bounds, validity criteria, and result files.

---

## 1. Traceability Matrix: Claims to Source Data

Every number in the project reports traces directly to an immutable raw file in `experiments/t4-remanence/results/raw/`:

| Metric / Claim | Exact Source File | Underlying Values / Evidence |
|---|---|---|
| **Pre-Matrix Validation** | `results/raw/validation_20261005T082955Z.json` | 4,194,304 / 4,194,304 full matches ($LR=1.0$), 41,943 planted recovered, 0 false pos |
| **Post-Matrix Validation** | `results/raw/validation_20261006T151238Z.json` | Re-verified post 510 trials: 100% sensitivity on planted, 0 false pos |
| **420 Valid Cross-Process Trials** | `results/raw/matrix_20261005T083343Z.jsonl` | Exactly 420 lines with `exact_block_matches: 0`, `lr: 0.0`, `valid: true` |
| **30 Intra-Process Controls** | `results/raw/matrix_20261005T083343Z.jsonl` | Exactly 30 lines for `same_process_reuse`, all with 16,777,216 matches ($LR=1.0$) |
| **60 Invalid Trials** | `results/raw/matrix_20261005T083343Z.jsonl` | 30 lines `size_85pct_vram` + 30 lines `alloc_fragmented`, all `victim_exit_code_-1` |
| **Guaranteed Overlap ($n=90$)** | `results/raw/matrix_20261005T083343Z.jsonl` | 30 trials `probe_all_free_vram`, 30 `exit_sigkill_all_free`, 30 `exit_no_destroy_all_free` |
| **Task 4A Allocator Retention ($n=180$)** | `results/raw/task4_allocator_20261006T151854Z.jsonl` | 150 trials with $LR = 1.000$, 30 trials (`larger`) with $LR = 0.000$ |
| **Concurrent Victim Holding Telemetry** | `results/raw/matrix_20261005T083343Z.jsonl` (trial 1) | Free VRAM before victim: $14,705.81\text{ MiB}$; at probe start: $13,579.81\text{ MiB}$ ($\Delta = 1,126\text{ MiB}$) |
| **Hardware Manifest** | `results/raw/env_20261005T083343Z.json` | Tesla T4, driver `595.91.07`, CUDA 12.4, manifest hash `13bd80bb771e4758...` |

---

## 2. Cross-Process Matrix Results Table (Task 3)

| Configuration | Factor Tested | Probe Mode | Page Overlap | $N_{\text{sched}}$ | $n_{\text{val}}$ | Exact Matches | Mean $LR$ | 95% Wilson CI | Rule-of-3 Upper | Pre-Registered Verdict |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `baseline` | 1 GiB, clean, 0s delay | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `size_256mib` | 256 MiB allocation | fixed (256 MiB) | No (~1.9%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `size_4gib` | 4 GiB allocation | fixed (4 GiB) | No (~30.8%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `size_85pct_vram` | ~11.3 GiB buffer | fixed (~11.3 GiB) | No | 30 | 0 | 0 | 0.0000 | N/A | N/A | **INCONCLUSIVE (Timeout)** |
| `probe_all_free_vram` | Clean exit teardown | all_free (~13.3 GiB) | **Yes (>99.5%)** | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Guaranteed Overlap)** |
| `exit_sigkill` | Uncaught SIGKILL | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `exit_sigkill_all_free` | SIGKILL teardown | all_free (~13.3 GiB) | **Yes (>99.5%)** | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Guaranteed Overlap)** |
| `exit_no_destroy` | Context un-destroyed | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `exit_no_destroy_all_free`| Context leak teardown | all_free (~13.3 GiB) | **Yes (>99.5%)** | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Guaranteed Overlap)** |
| `delay_0.1s` | 100 ms teardown delay | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `delay_1.0s` | 1.0 s teardown delay | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `delay_10.0s` | 10.0 s teardown delay | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `delay_60.0s` | 60.0 s teardown delay | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `alloc_fragmented` | 4 KiB–2 MiB blocks | fixed (1 GiB) | No | 30 | 0 | 0 | 0.0000 | N/A | N/A | **INCONCLUSIVE (Timeout)** |
| `probe_backend_torch` | PyTorch no-cache | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `concurrent_victim_alive`| Live victim holding VRAM| all_free (~12.2 GiB) | **Yes** | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Sanity Check)** |
| `same_process_reuse` | Intra-process control | fixed (1 GiB) | **Yes (100%)** | 30 | 30 | 16,777,216 | 1.0000 | [0.887, 1.000] | N/A | **CONTROL_POSITIVE_CONFIRMED** |

---

## 3. PyTorch In-Process Multi-Tenant Results Table (Task 4 Part A)

Tested under PyTorch standard caching allocator (`PYTORCH_NO_CUDA_MEMORY_CACHING=0`):

| Test Variant | Tenant A Allocation | Tenant B Request | Ptr Reused? | Exact Match Blocks | Mean Lexical Recovery ($LR$) | Physical Allocator Behavior |
|---|---|---|:---:|:---:|:---:|---|
| `same_size_16mib` | 16 MiB allocated & freed | 16 MiB requested | 100% (30/30) | 262,144 | **1.0000** | Direct block cache hit; unscrubbed |
| `same_size_32mib` | 32 MiB allocated & freed | 32 MiB requested | 100% (30/30) | 524,288 | **1.0000** | Direct block cache hit; unscrubbed |
| `same_size_64mib` | 64 MiB allocated & freed | 64 MiB requested | 100% (30/30) | 1,048,576 | **1.0000** | Direct block cache hit; unscrubbed |
| `size_mismatch_smaller`| 32 MiB allocated & freed | 16 MiB requested | 100% (30/30) | 262,144 | **1.0000** | Block split; head segment given to Tenant B |
| `size_mismatch_larger` | 16 MiB allocated & freed | 32 MiB requested | 0% (0/30) | 0 | **0.0000** | Cached block too small; driver allocates fresh zeroed pages |
| `allocation_order` | T1 (16M) then T2 (16M) freed | B1 (16M) then B2 (16M) | 100% (LIFO) | 524,288 | **1.0000** | Strict LIFO cache order; B1 gets T2, B2 gets T1; both leak |
