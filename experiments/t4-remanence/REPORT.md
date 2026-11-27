# GPU VRAM Remanence Investigation: Final Empirical Report

**Date of Execution:** 2026-10-05 to 2026-10-06  
**Hardware Platform:** AWS EC2 `g4dn.xlarge` — NVIDIA Tesla T4 (15,360 MiB VRAM), Driver 595.91.07 (CUDA 13.2 capability, PyTorch CUDA 12.4 runtime), Ubuntu 22.04 LTS (kernel 6.8.0-1017-aws)  
**Environment Manifest Hash:** `13bd80bb771e4758cf72d8af01cb456c52a3f29a98118cb5977fb4fd22338baf`  
**Pre-Registration Amendments:** `PREREGISTRATION_AMENDMENT.md` (Amendment 001) & `PREREGISTRATION_AMENDMENT_002.md` (Amendment 002)  
**Archived Pilot Data:** Preserved unchanged in `results/pilot_v1/` (labelled: *pilot, n=2 per config, superseded*)

---

## 1. Executive Summary

This study investigated whether sensitive cryptographic data written to GPU VRAM by a victim process can be recovered by an unprivileged probe process under multi-tenant conditions.

### Scope of Execution
* **What RAN:**
  1. **Cross-Process Matrix (TASK 3):** 510 total trials scheduled across 17 configurations. Exactly **420 VALID cross-process trials** and **30 VALID intra-process control trials** completed (total 450 valid trials).
  2. **Scanner Validation:** Both pre-matrix (`validation_20261005T082955Z.json`) and post-matrix (`validation_20261006T151238Z.json`) controls **PASSED** (100% sensitivity on planted blocks, 0.00% false positives).
  3. **In-Process Allocator Multi-Tenancy (TASK 4 Part A):** 180 valid trials ($n = 30$ across 6 conditions in `task4_allocator_20261006T151854Z.jsonl`).
* **What did NOT RUN / Inconclusive:**
  1. **`size_85pct_vram` & `alloc_fragmented` (60 trials):** Declared **INVALID / INCONCLUSIVE**. Both timed out (>300 seconds) on CPU-side pattern generation. Generator fixed in Amendment 003 (byte-identical, ~25× faster). Rerun Nov 2026 on driver 595.112.07: 30/30 valid each, 0 matches (Amendment 003 §4; separate environment).
  2. **CUDA MPS Matrix (TASK 5):** the October attempt stopped at $n = 5$ and was withdrawn (Amendment 003 §2; earlier drafts wrongly said $n = 8$). **Rerun and completed 2026-11-27** on driver 595.112.07: 90/90 valid, 0 matches; 0/60 with a full-coverage probe (upper bound $\le 5.0\%$). Clients ran one after another. Separate environment; see Amendment 004.
  3. **vLLM In-Process Canary (TASK 4 Part B):** **RUN 2026-11-27 in a HuggingFace serving loop** (not vLLM): co-resident code read the prior tenant's prompt in 30/30 trials; fixed by TenantIsolation (0/30). See `experiments/inprocess_isolation/PREREGISTRATION_4B.md`.
  4. **Dynamic Persistence Mode Toggling:** **NOT RUN**. Persistence mode remained ON throughout all cloud trials.

### Primary Empirical Findings
1. **Cross-Process Isolation:** Across all **420 valid cross-process trials**, **0 bytes of cross-process remanence were detected** ($LR = 0.00000000$, exact matches = 0).
2. **Guaranteed Overlap vs. Weak Evidence Distinction:**
   * In the **90 guaranteed-overlap cross-process trials** (`probe_all_free_vram`, `exit_sigkill_all_free`, `exit_no_destroy_all_free`), the probe allocated all available VRAM (~13.3 GiB / 13,616 MiB), guaranteeing physical page overlap. Zero leaks were detected (pooled Rule-of-Three upper bound: **$\le 3.3\%$**, Wilson 95% CI: $[0.000, 0.040]$). Note that this pooled bound combines clean, SIGKILL, and context-leak teardown modes.
   * In the **300 fixed-size cross-process trials** (1 GiB probe), sampling probability is $\approx 7.4\%$ per trial. The non-overlap probability across 30 trials is $\approx 9.3\%$. These provide **weak negative evidence** individually.
3. **In-Process Allocator Stale State (Task 4 Part A):**
   * When multiple tenants share a single Python process, PyTorch's caching allocator retains unscrubbed blocks in its memory pool.
   * **100% of Tenant A's pattern was recovered ($LR = 1.000$)** by Tenant B when allocating the same size or subdividing a larger block.
   * *Distinction:* This proves that **stale data exists in cached memory blocks**. It does NOT prove that standard LLM inference paths are exploitable (which requires reading past attention sequence lengths).

---

## 2. Pre-Registered Matrix Results

| Configuration | Factor Tested | Probe Mode | Physical Overlap? | $N_{sched}$ | $n_{val}$ | Exact Matches | Mean $LR$ | 95% Wilson CI | Rule-of-3 Upper | Pre-Registered Verdict |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `baseline` | 1 GiB, clean exit, 0s delay | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `size_256mib` | 256 MiB buffer | fixed (256 MiB) | No (~1.9%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `size_4gib` | 4 GiB buffer | fixed (4 GiB) | No (~30.8%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `size_85pct_vram` | ~11.3 GiB buffer | fixed (~11.3 GiB) | No | 30 | 0 | 0 | 0.0000 | N/A | N/A | **INCONCLUSIVE** (Timeouts); Nov 2026 rerun (driver 595.112.07): 30/30 valid, 0 matches |
| `probe_all_free_vram` | Clean exit | all_free (~13.3 GiB) | **Yes (>99.5%)** | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Guaranteed Overlap)** |
| `exit_sigkill` | Uncaught SIGKILL | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `exit_sigkill_all_free` | SIGKILL teardown | all_free (~13.3 GiB) | **Yes (>99.5%)** | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Guaranteed Overlap)** |
| `exit_no_destroy` | Context leak (no free) | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `exit_no_destroy_all_free`| Context leak teardown | all_free (~13.3 GiB) | **Yes (>99.5%)** | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Guaranteed Overlap)** |
| `delay_0.1s` | 100 ms teardown delay | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `delay_1.0s` | 1.0 s teardown delay | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `delay_10.0s` | 10.0 s teardown delay | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `delay_60.0s` | 60.0 s teardown delay | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `alloc_fragmented` | 4 KiB–2 MiB chunks | fixed (1 GiB) | No | 30 | 0 | 0 | 0.0000 | N/A | N/A | **INCONCLUSIVE** (Timeouts); Nov 2026 rerun (driver 595.112.07): 30/30 valid, 0 matches |
| `probe_backend_torch` | PyTorch no-cache backend | fixed (1 GiB) | No (~7.4%) | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Weak Evidence)** |
| `concurrent_victim_alive`| Live victim holding VRAM | all_free (~12.2 GiB) | **Yes** | 30 | 30 | 0 | 0.0000 | [0.000, 0.113] | 10.0% | **NO_LEAK_OBSERVED (Sanity Check)** |
| `same_process_reuse` | Intra-process control | fixed (1 GiB) | **Yes (100%)** | 30 | 30 | 16,777,216 | 1.0000 | [0.887, 1.000] | N/A | **CONTROL_POSITIVE_CONFIRMED** |

![Detection Rate](figures/detection_rate_matrix.png)

---

## 3. Methodological & Statistical Analysis

### Physical Page Overlap
On the Tesla T4 (~13.3 GiB / 13,616 MiB free VRAM):
* When a victim process exits and a probe allocates 1 GiB, the driver selects pages from the 13.3 GiB pool. Under uniform random selection, the overlap probability is $\approx 7.4\%$. Across 30 trials, the probability of 0 overlaps is $\approx (1 - 0.074)^{30} \approx 9.3\%$.
* When the probe allocates `all_free` (~13.3 GiB, leaving a 64 MiB safety buffer), $>99.5\%$ of freed physical pages are guaranteed to be mapped into the probe. Across the 3 guaranteed-overlap configurations ($n = 90$ trials), zero remanence was observed.

### Driver Internals: Hypothesis vs. Empirical Observation
> [!NOTE]
> The empirical results demonstrate that probe allocations receive zeroed bytes. However, **this experiment cannot determine whether physical pages are scrubbed upon process teardown (scrub-on-free) or upon subsequent allocation (scrub-on-alloc)**. Any assertion regarding the driver's internal zeroing timeline is a **hypothesis (not measured)**.

### Concurrent Victim Sanity Check
Telemetry from `concurrent_victim_alive` verified the orchestration:
* $\text{Free VRAM}_{\text{pre-victim}} = 14,705.81\text{ MiB}$
* $\text{Free VRAM}_{\text{probe-start}} = 13,579.81\text{ MiB}$ (Drop due to victim: **$1,126.00\text{ MiB}$**, confirming victim was holding memory).
* Probe subsequently allocated $13,516.00\text{ MiB}$, leaving $63.81\text{ MiB}$ free.
* Zero leakage was detected, confirming that the probe is not assigned pages actively held by another process.

---

## 4. In-Process Multi-Tenant Allocator Test (Task 4 Part A)

PyTorch's caching allocator was evaluated across 180 trials ($n = 30$ per condition):

| Test Variant | Tenant A Action | Tenant B Request | Ptr Reused? | Exact Matches | Mean LR | Interpretation |
| :--- | :--- | :--- | :---: | :---: | :---: | :--- |
| `same_size_16mib` | Alloc & free 16 MiB | Alloc 16 MiB | 100% (30/30) | 262,144 | **1.0000** | Full block reuse without zeroing |
| `same_size_32mib` | Alloc & free 32 MiB | Alloc 32 MiB | 100% (30/30) | 524,288 | **1.0000** | Full block reuse without zeroing |
| `same_size_64mib` | Alloc & free 64 MiB | Alloc 64 MiB | 100% (30/30) | 1,048,576 | **1.0000** | Full block reuse without zeroing |
| `size_mismatch_smaller`| Alloc & free 32 MiB | Alloc 16 MiB | 100% (30/30) | 262,144 | **1.0000** | Block subdivision; head chunk reused |
| `size_mismatch_larger` | Alloc & free 16 MiB | Alloc 32 MiB | 0% (0/30) | 0 | **0.0000** | Block too small; fresh driver alloc returned |
| `allocation_order` | Free T1 then T2 | Alloc B1 then B2 | 100% (LIFO) | 524,288 | **1.0000** | Strict LIFO cache reuse; both blocks retain data |

![Task 4 Allocator Recovery](figures/task4_allocator_recovery.png)

> [!WARNING]
> **Distinction: Stale State vs. Exploitability:**  
> These trials confirm that **stale data exists in PyTorch's process-level memory pool**. However, whether this stale data is **exploitable** depends on the application layer. In standard LLM inference, attention masks and sequence length counters prevent queries from reading past valid token bounds. Stale data in unwritten block positions is only exposed if a model or custom kernel reads beyond valid sequence positions.

---

## 5. Threats to Validity

1. **Hardware & Architecture:** Tested on AWS EC2 `g4dn.xlarge` (NVIDIA Tesla T4, Turing TU104). Does not generalize to Ampere, Hopper, or Blackwell without replication.
2. **Driver Version:** Evaluated on driver `595.91.07`.
3. **Region & Virtualization:** Conducted in AWS `ap-south-1` under the Nitro hypervisor.
4. **Synthetic Nonce Pattern:** Structured 64-byte blocks were used rather than real KV-cache activation tensors.
5. **Hardware Discrepancy Confirmation:** The local laptop GPU was verified via `nvidia-smi` as an **NVIDIA GeForce RTX 2050** (4096 MiB VRAM, Driver 555.97), resolving the documentation discrepancy.

---

## 6. Traceability Matrix: Report Claims to Raw Results

| Report Claim | Supporting Result File | Metric / Key Value |
| :--- | :--- | :--- |
| Pre-matrix validation passed | `results/raw/validation_20261005T082955Z.json` | `all_passed: true`, 4,194,304/4,194,304 exact matches |
| Post-matrix validation passed | `results/raw/validation_20261006T151238Z.json` | `all_passed: true`, 4,194,304/4,194,304 exact matches |
| 420 cross-process trials with 0 leaks | `results/raw/matrix_20261005T083343Z.jsonl` | 420 lines with `exact_block_matches: 0`, `lr: 0.0` |
| 30 same-process control trials with 100% recovery | `results/raw/matrix_20261005T083343Z.jsonl` | 30 lines with `exact_block_matches: 16777216`, `lr: 1.0` |
| 60 invalid timeout trials recorded | `results/raw/matrix_20261005T083343Z.jsonl` | 60 lines with `valid: false`, `invalid_reason: victim_exit_code_-1` |
| Guaranteed overlap zero remanence ($n=90$) | `results/raw/matrix_20261005T083343Z.jsonl` | 30 trials each for `probe_all_free_vram`, `exit_sigkill_all_free`, `exit_no_destroy_all_free` |
| PyTorch in-process stale state retention ($n=180$) | `results/raw/task4_allocator_20261006T151854Z.jsonl` | 150 trials with `lr: 1.0000`, 30 trials (`larger`) with `lr: 0.0000` |
| CUDA MPS: 90 trials, 0 matches (Nov 2026) | `results/raw/rerun_20261127_mps/matrix_mps_20261127T115257Z.jsonl` | 90 valid; `exact_block_matches: 0` (Amendment 004) |
| Exact hardware & driver environment | `results/raw/env_20261005T083343Z.json` | `Tesla T4`, `driver_version: 595.91.07`, `cuda_driver_version: 12.4` |
