# Pilot Validity Audit

**Date:** 2026-10-05  
**Auditor:** Task-1 automated review  
**Pilot data archived at:** `results/pilot_v1/` (untouched)  
**Source file audited:** `results/pilot_v1/matrix_20261004T195410Z.jsonl`  
**Scanner validation referenced:** `results/pilot_v1/validation_20261004T192915Z.json`

---

## §1a — Concurrent-Victim Check

### Observation

The pilot `concurrent_victim_alive` config ran with `probe_mode=all_free`.
The probe allocated "all available VRAM" while the victim was allegedly still
holding its 1 GiB allocation. Results from the two concurrent trials:

| Trial | Probe allocated (MiB) | Expected if victim holds 1 GiB | Delta |
|---|---|---|---|
| 2 | **13,514** | ≤ 13,616 − 1,024 = **12,592** | +922 MiB |
| 9 | **12,490** | ≤ 12,592 | −102 MiB |

For reference: the `probe_all_free_vram` (victim exited cleanly) config
consistently allocated **13,616 MiB**, which represents the baseline free VRAM
when no victim is running.

**Expected free VRAM if victim holds 1 GiB:** ≈ 13,616 − 1,024 = **12,592 MiB**

### What the code actually does

Tracing `run_matrix.py` → `run_victim_background` → `victim.py` (`exit_mode=hold`):

1. **`run_victim_background`** starts victim with `exit_mode=hold`. Victim allocates
   its 1 GiB, writes the pattern, synchronizes, writes `victim_alloc_end_ts` to
   the trial record file, then enters `while True: time.sleep(1)`.
2. **Orchestrator** polls the trial record file for `victim_alloc_end_ts` with a
   15-second deadline (line 346–355 of `run_matrix.py`).
3. **Probe starts** as soon as `victim_alloc_end_ts` appears in the record.

### Root cause of the discrepancy

**Trial 2 (13,514 MiB allocated by probe — too large):**  
Trial 2 was the **first** concurrent trial (index within config = 0). The probe
allocated 13,514 MiB — only 102 MiB less than the no-victim baseline of
13,616 MiB, and **922 MiB more than the expected 12,592 MiB**. This strongly
suggests that when the probe's `cuMemAlloc` call executed, the victim's 1 GiB
was **not yet mapped to physical pages** (i.e., lazy allocation on first
write/access had not completed, or the victim's allocation had already been
released back to the driver by the time the probe allocated). There is no
`cuMemGetInfo` log in any trial record to confirm this; the logging was absent
from the pilot harness.

Additionally, the probe log for trial 2 says:  
`WARNING: No nonce in trial record. Doing partial scan only.`  
This means the victim had NOT written its nonce to the trial record when the
probe started — confirming that the victim's `victim_alloc_end_ts` polling
condition was satisfied (the field appeared) but the victim had not finished
writing the full pattern and nonce to the record. The handshake signal was
insufficient.

**Trial 9 (12,490 MiB — plausible but still problematic):**  
Trial 9 allocated 12,490 MiB — very close to the expected 12,592 MiB (delta:
−102 MiB). This is within the expected range, but:
- Again, `WARNING: No nonce in trial record` — no nonce, so no exact-match scan.
- The delta of 102 MiB could be due to CUDA driver internal allocations, OS
  overhead, or fragmentation. This trial is closer to valid but still lacks
  the critical free-VRAM telemetry to confirm.

### Validity verdict

Using the pre-registered validity rule (paraphrased here, to be codified in
the fixed harness):
> A concurrent trial is VALID only if `free_vram_at_probe_alloc` is lower than
> `free_vram_before_victim` by at least 80% of `victim_size_bytes`.

Required: `free_vram_before_victim − free_vram_at_probe_alloc ≥ 0.8 × 1,024 MiB = 819 MiB`

| Trial | Probe allocated | Baseline free | Estimated victim held | Verdict |
|---|---|---|---|---|
| 2 | 13,514 MiB | 13,616 MiB | **102 MiB (< 819 MiB required)** | **INVALID** |
| 9 | 12,490 MiB | 13,616 MiB | **1,126 MiB (≥ 819 MiB)** | Plausibly VALID, but unverifiable without telemetry |

**Formal verdict: BOTH concurrent trials are EXCLUDED from the matrix results
because the pilot harness lacked the required `cuMemGetInfo` logging and the
victim-ready handshake was incomplete (no nonce written before probe started).**

### Fix required (TASK 2)

1. **Victim-ready sentinel:** victim must write a sentinel file
   (`trial_N.ready`) AFTER pattern is fully written AND nonce is committed to
   the trial record. Probe waits for this sentinel, not just `victim_alloc_end_ts`.
2. **free-VRAM logging:** both victim (before alloc, after alloc) and probe
   (at probe-start, at probe-alloc) must call `cuMemGetInfo` and store the
   values in the trial record.
3. **VALID/INVALID flag:** computed from free-VRAM deltas and stored per trial.

---

## §1b — Page-Overlap Argument

### When overlap is GUARANTEED

Physical page overlap between the victim's former pages and the probe's
allocation is guaranteed **only** when the probe allocates **all available
free VRAM** immediately after the victim exits. In this case:

- The victim's pages are freed back to the CUDA driver's page pool.
- The only other consumer is the probe (no other CUDA context on the device).
- The probe's `all_free` allocation necessarily maps those exact pages.

This holds only if:
- No other CUDA context is active on the device.
- The delay between victim exit and probe allocation is short enough that the
  driver has not returned pages to the OS.
- The probe uses `cuMemAlloc` / CuPy raw API (not PyTorch caching allocator,
  which may subdivide allocations from its own pool).

### When overlap is NOT guaranteed

A fixed-size probe (e.g., 1 GiB) allocates a portion of free VRAM selected
by the CUDA driver. The driver may assign the probe any 1 GiB of the available
pool. If the GPU had significant pre-existing free VRAM beyond the victim's
1 GiB, the probe may receive entirely different physical pages.

On the T4 (15.6 GiB total, ≈13.6 GiB free before victim):
- Victim allocates 1 GiB → leaves ≈12.6 GiB free.
- Victim exits → ≈13.6 GiB free again.
- Fixed-size probe allocates 1 GiB.
- Probability of overlap: **≈7%** (1 / 13.6) if the driver picks uniformly
  at random, which it does not (it tends to reuse recently freed pages), so
  overlap probability is higher in practice — but NOT guaranteed.

### Pilot configurations: overlap guarantee status

| Config | Probe mode | Exit mode | Overlap guaranteed? |
|---|---|---|---|
| `baseline` | fixed_size | clean | **NO** |
| `exit_sigkill` | fixed_size | sigkill | **NO** |
| `probe_all_free_vram` | all_free | clean | **YES** |
| `concurrent_victim_alive` | all_free | concurrent | **YES** (victim held 1 GiB) — but validity disputed per §1a |
| `same_process_reuse` | fixed_size | same_process | **YES** (intra-process; realloc gets same pool block) |

**Implication:** The pilot results for `baseline` and `exit_sigkill` cannot
rule out remanence. They only rule out remanence in a 1 GiB region that may
or may not overlap with the victim's pages. The result "0 exact matches" is
consistent with both "no remanence" and "probe didn't land on victim's pages."

The `probe_all_free_vram` result (n=2, 0 matches in 13,616 MiB after clean exit)
is the only cross-process result with guaranteed overlap. Given n=2, it is
INCONCLUSIVE (insufficient trials for pre-registered verdict).

---

## §1c — Scanner Validation

The scanner was validated on the Tesla T4 before the pilot matrix run.
Validation output file: `results/pilot_v1/validation_20261004T192915Z.json`

**Results:**
- Control 1 (all-zero buffer): PASS — 0 matches found.
- Control 2 (planted pattern, exact): PASS — all planted blocks detected.
- Control 3 (partial match, 8-byte fragment): PASS — fragments detected.

**No bugs found in the scanner logic itself.**

The scanner must be re-run before and after the full matrix. The pre-matrix
run has been executed (the pilot validation). The post-matrix run is NOT YET
DONE (will be done after TASK 3 matrix).

**Scanner version hash** was NOT recorded in pilot trial records. TASK 2
will add this field to every trial.

---

## §1d — Other Bugs Found

### Bug 1: Nonce missing from concurrent trial records

The probe log for both concurrent trials shows:  
`WARNING: No nonce in trial record. Doing partial scan only.`

This means no exact-match scan was performed — only `nonzero_fraction` and
entropy metrics. The scan result for these trials does not tell us whether the
probe observed the victim's specific pattern. The harness was polling for
`victim_alloc_end_ts`, but the victim writes `nonce_hex` to the record in the
same atomic JSON write. The race condition: the probe started before the victim
finished writing the JSON record.

**Root cause:** The victim writes the trial record (`json.dump`) AFTER completing
the pattern write + synchronize + setting exit timestamp. The orchestrator
polls for `victim_alloc_end_ts` in this record. In the first concurrent trial
(trial 2), the polling loop broke on a JSON parse where `victim_alloc_end_ts`
was visible but before `nonce_hex` was committed (a write interleaving
possibility if the file was read mid-write). More likely: trial 2 raced
because the victim had not yet written any fields — the 15-second deadline
passed before `victim_alloc_end_ts` appeared, and the probe ran without any
victim-written data. This is consistent with trial 2 allocating 13,514 MiB
(victim not yet holding memory).

**Fix:** Sentinel file approach (§1a fix). The sentinel is written only after
the full trial record JSON is flushed and closed.

### Bug 2: `victim_exit_ts` and `victim_alloc_end_ts` are conflated

In `victim.py` (line 165–166), `victim_exit_ts` is set BEFORE the trial
record is written:
```python
victim_exit_ts = time.time()
trial_record["victim_exit_ts"] = victim_exit_ts
# ... then json.dump()
```
The victim then enters `hold` mode (infinite sleep). The `victim_exit_ts` field
therefore records NOT the actual process exit time but the time the victim
finished writing its record. The actual process termination is when the
orchestrator calls `victim_proc.terminate()` — which is AFTER the probe
finishes. This is confusing and can mislead analysis. For the `hold` mode, the
field should be renamed `victim_ready_ts` or `victim_hold_start_ts`.

### Bug 3: Report overclaims driver internals

`REPORT.md` (as generated by `analyze.py`) and `COMPREHENSIVE_EXPERIMENT_RESULTS.md`
contain statements such as:
- "The NVIDIA kernel module traps process death and zeroes pages before returning
  them to the page pool."
- "Driver-level zeroing appears to be unconditional."

These statements are NOT supported by the experiment. The experiment shows only
that the probe observed zero bytes. This is consistent with:
1. The driver scrubbing pages on free/teardown (hypothesis A).
2. The driver scrubbing pages on allocation (hypothesis B).
3. The probe not landing on the victim's pages (given fixed_size probe).

The experiment cannot distinguish A from B. These statements must be removed
or replaced with: "The probe observed zero bytes in all N trials. This is
consistent with either scrub-on-free or scrub-on-alloc behavior; the experiment
cannot distinguish between them."

### Bug 4: GPU naming discrepancy

- Earlier repository documentation (`PROJECT_ARCHITECTURE.md`, `RUNBOOK.md`
  initial draft): GPU described as "RTX 3050".
- Pilot environment manifests (`env_20261004T192915Z.json`): GPU is "Tesla T4".
- A prior local pilot (Windows): GPU is "NVIDIA RTX 2050" (or similar — the
  exact string from the Windows manifest was not captured in this summary).

**Resolution needed from user:** Which GPU is the local development machine?
The RTX 2050 / RTX 3050 discrepancy may be a typo in earlier docs, or there
may be two different machines. The T4 is confirmed correct for the AWS g4dn.xlarge.

### Bug 5: `probe_mode` not in pilot matrix for `exit_sigkill` and `exit_no_destroy`

Per the pre-registration, each victim exit mode should be run with BOTH
`fixed_size` AND `all_free` probe modes. The pilot only ran:
- `exit_sigkill` + `fixed_size` ✓
- `exit_sigkill` + `all_free` ✗ (not in matrix)
- `exit_no_destroy` + `fixed_size` ✓ (would be, but `exit_no_destroy` was
  replaced by `no_destroy` — actually `no_destroy` is not in the pilot at
  all; the pilot only has `baseline`, `exit_sigkill`, `probe_all_free_vram`,
  `concurrent_victim_alive`, `same_process_reuse`)
- `exit_no_destroy` + `all_free` ✗ (not in matrix)

The `no_destroy` exit mode (context leak) was defined in `victim.py` but not
added to the `build_config_matrix()` function in `run_matrix.py`.

**Fix:** Add `no_destroy` to matrix configs, and add `all_free` variants for
every exit mode.

---

## Summary of Findings

| Finding | Severity | Fix required |
|---|---|---|
| Concurrent trial 2: victim not holding memory at probe alloc | **Critical** | Sentinel handshake + free-VRAM telemetry |
| Concurrent trial 9: no nonce in record (partial scan only) | **Critical** | Sentinel handshake (sentinel only after nonce written) |
| Fixed-size probe: page overlap NOT guaranteed | **High** | Document per config; add all_free variants for all exit modes |
| No `cuMemGetInfo` logging | **High** | Add to victim and probe |
| No scanner version hash in trial records | **Medium** | Add to trial schema |
| `victim_exit_ts` misleading in `hold` mode | **Medium** | Rename to `victim_ready_ts` |
| Report overclaims driver internals | **High** | Rewrite affected sections |
| GPU naming discrepancy | **Medium** | User clarification needed |
| `no_destroy` exit mode missing from matrix | **Medium** | Add to build_config_matrix() |
| `all_free` probe variant missing for exit modes | **Medium** | Add to build_config_matrix() |

**All cross-process pilot results are INCONCLUSIVE** due to n=2 (below the
pre-registered minimum of n=30). The same-process-reuse control results are
VALID and demonstrate the scanner works (LR=1.0, exact_matches=16,777,216).

No evidence of remanence was found in the pilot, but the pilot had insufficient
power and methodology gaps to draw any conclusion.

---

*End of audit. Proceed to TASK 2 (harness fixes) before running the full matrix.*
