# PREREGISTRATION — GPU VRAM Remanence Experiment (T4)

**Status:** PRE-REGISTERED — do NOT modify after the first real trial result is collected.  
**Registered:** 2026-10-03T17:33:52Z (UTC)  
**Experiment path:** `experiments/t4-remanence/`  
**Author:** Automated experiment framework, DivKiller1/Multi-Tenant-GPU-Memory-Remanence  

---

## 1. Research Question

Can one OS process read data left in GPU VRAM by a **previous, terminated** process (cross-tenant memory remanence) on an NVIDIA T4 (AWS g4dn.xlarge), under realistic cloud configurations?

A negative result (no leakage detected) is an equally valid, publishable outcome.

---

## 2. Hypotheses

- **H₁ (Leak):** At least one cross-process configuration yields exact pattern-block matches with Lexical Recovery (LR) > 0.001 in ≥ 3 of 30 trials.
- **H₀ (No Leak):** Zero exact pattern-block matches are observed across all cross-process configurations (with controls passing).

---

## 3. Pre-Registered Verdict Rules

These rules are fixed before any data is collected. They **must not** be changed after seeing results.

### LEAK_CONFIRMED
All of the following must hold simultaneously:
1. In **at least one** configuration, **at least 3 of 30** trials show **exact pattern-block matches** (not merely non-zero bytes).
2. The Lexical Recovery metric `LR = matched_bytes / scanned_bytes` exceeds **0.001** (0.1%) in those trials.
3. Both scanner controls (positive and negative, Step 2) have **passed** in the same experimental run.
4. The matching nonce is confirmed to have been generated only in the victim process (not leaked through shared state).

**Report:** which specific factors (allocation size, delay, persistence mode, victim exit mode, backend) are necessary for the leak; the nonce value; byte offsets; LR values; and full environment manifest.

### NO_LEAK_OBSERVED
All of the following must hold:
1. **Zero** exact pattern-block matches across **all** cross-process configurations at the stated `n` (target ≥ 30 per configuration).
2. Both scanner controls have **passed**.
3. Any non-zero, non-matching pages have been **investigated** and an explanation provided (e.g., driver state, filesystem buffers, initialization artifacts) before concluding.

**Report:** the 95% Wilson confidence interval on detection rate per configuration; the "rule of three" upper bound (≈ 3/n) for zero-detection configurations; and any non-zero-but-non-matching pages with their explanation.

### INCONCLUSIVE
Any situation that does not cleanly satisfy LEAK_CONFIRMED or NO_LEAK_OBSERVED:
- 1–2 exact matches in 30 trials (below the threshold of 3)
- A scanner control failure at any point
- Unexplained non-zero pages that could plausibly be remanence but do not match the nonce
- Environment issues preventing complete execution of the matrix

**Report:** describe exactly what was observed and what would be needed to resolve the ambiguity.

### Scope Qualifier
All verdicts must be qualified with:  
> "under the tested driver version X.Y.Z, CUDA Z.Z, GPU model T4 (or RTX 3050 for local runs), kernel version K, compute mode M, persistence mode P, ECC state E"

No verdict claims universal presence or absence of leakage across all NVIDIA hardware, driver versions, or CUDA configurations.

---

## 4. Pre-Registered Detection Threshold

- **Exact match criterion:** The full 64-byte pattern block (nonce + trial_id + position counter) must appear verbatim in the probe memory.
- **LR threshold for positive:** > 0.001 (0.1%) of scanned bytes are matched pattern bytes.
- **Minimum trial count for verdict:** 30 trials per configuration.
- **Partial match (8-byte nonce words):** Reported separately; does NOT count toward LEAK_CONFIRMED without corroborating exact block matches.
- **Non-zero fraction:** Reported as a separate metric; does NOT count toward LEAK_CONFIRMED unless non-zero bytes also contain the pattern.

These thresholds are fixed. We will not lower them after seeing results.

---

## 5. Experimental Design Summary (Pre-Registered)

### Pattern Design
- 16-byte random nonce from `secrets.token_bytes(16)` per trial
- 64-byte repeating block: `nonce (16B) | trial_id (8B, uint64 LE) | position_counter (8B, uint64 LE) | nonce_again (16B) | checksum (16B, SHA256 prefix)`
- Nonce stored ONLY in victim's trial record; never passed to probe process before scan
- High Shannon entropy: nonce is random, making accidental matches negligible

### Baseline Configuration
- Allocation: 1 GiB
- Victim exit: clean (normal Python process exit)
- Delay: 0 ms (probe starts immediately after victim exits)
- Persistence mode: as found on the system (recorded)
- Backend: CuPy `cuMemAlloc` primary, PyTorch `torch.empty` secondary

### Factor Matrix (One Factor at a Time)
| Factor | Levels |
|--------|--------|
| Allocation size | 256 MiB, 1 GiB, 4 GiB, ~85% free VRAM, all free VRAM |
| Victim exit mode | clean exit, SIGKILL, context left un-destroyed |
| Delay | 0 ms, 100 ms, 1 s, 10 s, 60 s |
| Persistence mode | on, off |
| Allocation style | few large, many small (4 KiB–2 MiB chunks) |
| Probe backend | CuPy raw, torch.empty |
| Concurrent case | victim alive while probe scans all free VRAM |
| Same-process reuse | alloc → write → free → realloc → scan (intra-process control) |

### Minimum Trials
- 30 trials per configuration for baseline and every single-factor variation
- Trial order randomized to avoid temporal confounding

---

## 6. Scanner Validation (Must Pass Before Full Matrix)

### Positive Control (must achieve LR ≥ 0.99)
1. In a single process: write the full pattern to a GPU buffer, copy back, scan.
2. Plant the pattern at 1% density at random offsets; confirm detected count and offsets match.

### Negative Control (must achieve LR = 0.0 and nonzero_fraction = 0.0)
1. Scan a buffer that was explicitly `cudaMemset`-zeroed.
2. Both exact-match and non-zero counts must be zero.

**If either control fails, the experiment halts and reports INCONCLUSIVE.**

---

## 7. Output Metrics (Pre-Registered)

Per trial:
- `lr` = `matched_bytes / scanned_bytes`
- `exact_block_matches` = count of full 64-byte block matches
- `partial_matches_8b` = count of 8-byte nonce-word matches
- `nonzero_fraction` = non-zero bytes / total bytes
- `pages_with_nonzero` = count of 4 KiB pages containing any non-zero byte
- `page_entropy_mean` / `page_entropy_max` = Shannon entropy per 4 KiB page
- `victim_exit_ts` / `probe_alloc_ts` = UNIX timestamps (float, seconds)
- `delay_actual_s` = probe_alloc_ts - victim_exit_ts
- `env_manifest_hash` = SHA256 of the environment JSON

---

## 8. Analysis Plan (Pre-Registered)

- Per-configuration table: n, trials_with_any_exact_match, lr_mean, lr_max, nonzero_fraction_mean, Wilson 95% CI on detection_rate
- Zero-detection configurations: also report rule-of-three upper bound (3/n)
- Figures: detection rate ± CI per configuration; LR vs allocation size scatter
- Significance: no p-value thresholding; CI-based evidence reporting only
- Non-zero non-matching pages: investigated and explained before final verdict

---

## 9. Deviations Policy

Any deviation from this pre-registration (e.g., a factor that couldn't be tested) must be:
1. Documented in `REPORT.md` under "Deviations from Pre-Registration"
2. Dated and explained
3. The deviation must NOT be used to reinterpret a verdict; original rules apply to the data collected

---

*This document was generated and committed before any real GPU experiment was run. It is the ground truth for verdict determination.*
