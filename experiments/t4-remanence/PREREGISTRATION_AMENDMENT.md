# Pre-registration Amendment 001

**Date:** 2026-10-05  
**Status:** Committed BEFORE the first matrix run under the amended rules.  
**Author:** Automated harness corrector, TASK 2.

---

## Reason for Amendment

The TASK 1 validity audit (`results/audit_pilot.md`) identified two classes
of methodology gaps in the original harness that require codification as
formal rules:

1. Concurrent-victim trials had no objective criterion for declaring a trial
   valid (i.e., confirming the victim was actually holding memory at probe
   allocation time).
2. Per-trial provenance fields (scanner version hash, `probe_alloc_mode`,
   `valid`/`invalid` flag) were absent from the trial schema.

These amendments DO NOT change any pre-registered detection thresholds or
verdict rules in `PREREGISTRATION.md`. They add objective trial-validity
criteria and extend the data schema.

---

## Amendment A — Concurrent-Trial Validity Rule

### New rule (to be applied to all `concurrent_victim_alive` trials):

A concurrent trial is **VALID** if and only if:

```
free_vram_before_victim − free_vram_at_probe_alloc ≥ 0.8 × victim_size_bytes
```

where:
- `free_vram_before_victim`: bytes free on the GPU immediately before the
  victim subprocess is started (measured by `cuMemGetInfo` in the orchestrator).
- `free_vram_at_probe_alloc`: bytes free on the GPU immediately before the
  probe subprocess calls its first `cuMemAlloc` / `torch.empty` (measured
  by `cuMemGetInfo` inside `probe.py`, logged to the trial record).
- `victim_size_bytes`: the victim's configured allocation in bytes.
- The factor 0.8 allows for CUDA driver internal bookkeeping overhead (e.g.,
  page tables, PTX JIT, CUDA context base overhead).

Trials failing this criterion are marked `valid: false` with
`invalid_reason: "concurrent_victim_not_holding"` and excluded from all
statistical analyses.

### Rationale

Without this rule, a concurrent trial where the victim has not yet allocated
(or has already exited before the probe starts) is indistinguishable in
outcomes from a valid concurrent trial where the victim is holding memory.
The free-VRAM delta provides an objective, hardware-measurable signal.

---

## Amendment B — Mandatory Trial Schema Fields

All future trial records must include the following additional fields:

| Field | Type | Description |
|---|---|---|
| `free_vram_before_victim_bytes` | int \| null | Free VRAM before victim starts (orchestrator, cuMemGetInfo). Null for same_process trials. |
| `free_vram_after_victim_alloc_bytes` | int \| null | Free VRAM after victim signals ready (victim, cuMemGetInfo, logged before writing sentinel). Null for same_process. |
| `free_vram_at_probe_start_bytes` | int \| null | Free VRAM at probe process start, before any allocation (probe.py, cuMemGetInfo). |
| `free_vram_at_probe_alloc_bytes` | int \| null | Free VRAM immediately after probe allocation (probe.py, cuMemGetInfo). |
| `victim_ready_ts` | float \| null | Timestamp when victim writes sentinel file (≠ victim_exit_ts for hold mode). |
| `probe_alloc_mode` | str | "fixed_size" or "all_free". |
| `scanner_version_hash` | str | SHA-256 of `remlib/scanner.py` at run time. |
| `env_manifest_hash` | str | Already present; verified still required. |
| `valid` | bool | Whether this trial meets all validity criteria. |
| `invalid_reason` | str \| null | Human-readable reason if valid=false, else null. |

---

## Amendment C — `probe_alloc_mode` Required for All Exit Modes

The pre-registration specifies both `fixed_size` and `all_free` probe modes for
each victim exit mode. The pilot matrix omitted the `all_free` variant for
`exit_sigkill` and `exit_no_destroy`. The matrix must include:

| Victim exit mode | `fixed_size` probe | `all_free` probe |
|---|---|---|
| clean | ✓ (baseline) | ✓ (probe_all_free_vram) |
| sigkill | ✓ | **ADD: exit_sigkill_all_free** |
| no_destroy | ✓ | **ADD: exit_no_destroy_all_free** |
| concurrent (hold) | N/A | ✓ (concurrent_victim_alive) |

The `no_destroy` config is also added to the matrix as it was defined in
`victim.py` but never included in `build_config_matrix()`.

---

## What Is NOT Changed

- Pre-registered detection thresholds (LR > 0.01, exact_block_matches > 0).
- Pre-registered verdict rules (NO_LEAK_OBSERVED, LEAK_DETECTED, INCONCLUSIVE).
- Minimum n=30 VALID trials per configuration for a conclusive verdict.
- Rule-of-three and Wilson 95% CI reporting requirements.
- The `same_process_reuse` intra-process control is unchanged.

---

*This amendment is the complete and final set of changes to methodology.
Any future changes require a new dated amendment committed before the runs
they affect.*
