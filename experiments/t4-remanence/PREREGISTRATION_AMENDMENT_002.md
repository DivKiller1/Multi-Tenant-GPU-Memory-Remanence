# Pre-Registration Amendment 002: Overlap-Aware Statistical Verdicts & Cross-Process Classification

**Date:** 2026-10-06  
**Status:** Adopted to formalize statistical power distinctions and correct trial categorization  
**Supersedes/Amends:** Extends `PREREGISTRATION_AMENDMENT.md` (Amendment 001)

---

## 1. Reason for Amendment

A rigorous review of the 510-trial matrix execution identified two statistical and methodological distinctions required for formal scientific reporting:

1. **Fixed-Size Probe Geometric Sampling Limitation:**
   On a device with ~13.3 GiB ($13,616$ MiB) of free VRAM, a fixed-size 1 GiB probe allocation covers only $\approx 7.4\%$ ($1024 / 13616$) of available physical memory pages. Assuming uniform random page selection by the CUDA driver, the probability that a 1 GiB probe completely misses the victim's 1 GiB freed pages across $n = 30$ independent trials is:
   $$\left(1 - \frac{1024}{13616}\right)^{30} \approx (0.9248)^{30} \approx 9.3\%$$
   While the driver's buddy allocator may favor recently freed pages (increasing empirical overlap), zero detections across $n=30$ fixed-size trials cannot mathematically rule out remanence at the standard $\alpha = 0.05$ threshold ($9.3\% > 5\%$).
   Therefore, fixed-size configurations provide **weak negative evidence** and must be distinguished from full-coverage configurations.

2. **Categorization of Cross-Process vs. Intra-Process Control Trials:**
   The matrix scheduled 510 total trials across 17 configurations. 60 trials were invalid (timeouts). Of the remaining 450 valid trials, exactly 30 belong to `same_process_reuse` (the intra-process positive control). The valid **cross-process** trial count is **420**, not 450.

---

## 2. Amended Verdict Rules

### Rule A: Non-Guaranteed-Overlap Configurations
Configurations using `probe_mode = fixed_size` (including `baseline`, `size_256mib`, `size_4gib`, `exit_sigkill`, `exit_no_destroy`, `delay_0.1s` through `delay_60.0s`, and `probe_backend_torch`) with 0 detections across $n = 30$ trials shall be reported as:
> **`NO_LEAK_OBSERVED (Weak Evidence / Low Overlap Probability)`**
> *Geometric non-overlap probability: $\approx 9.3\%$. Conclusive bounds require $n \ge 100$ or full-VRAM coverage.*

### Rule B: Guaranteed-Overlap Cross-Process Configurations
Configurations using `probe_mode = all_free` post-exit (`probe_all_free_vram`, `exit_sigkill_all_free`, `exit_no_destroy_all_free`) map all available VRAM (leaving only a ~64 MiB safety reserve), guaranteeing $>99.5\%$ physical page overlap.
* Individual configuration verdicts: **`NO_LEAK_OBSERVED`** ($n = 30$, Rule-of-Three bound $\le 10.0\%$).
* Pooled cross-process guaranteed-overlap bound ($n = 90$ composite trials): Rule-of-Three upper bound $\le \frac{3}{90} = \mathbf{3.33\%}$ (Wilson 95% CI: $[0.000, 0.040]$).
* *Note:* The pooled bound combines clean exit, SIGKILL, and context-leak teardown modes.

### Rule C: Status of Incomplete Configurations
* `size_85pct_vram` ($n=0$ valid, 30 timeouts): **`INCONCLUSIVE (Timeout)`**
* `alloc_fragmented` ($n=0$ valid, 30 timeouts): **`INCONCLUSIVE (Timeout)`**
* `persistence_mode_toggle`: **`NOT RUN`** (Driver persistence mode remained ON throughout cloud runs; toggling was not dynamically scheduled).
* `mps_cross_process`: **`INCONCLUSIVE / UNREPORTED`** (Terminated at $n=8$ valid trials; did not reach pre-registered $n=30$ threshold).
* `vllm_canary_part_b`: **`NOT RUN`** (vLLM not installed in target environment).

---

## 3. Corrected Telemetry Formula for Concurrent Sanity Check

For `concurrent_victim_alive`, the validity verification must evaluate:
$$\Delta_{\text{victim}} = \text{FreeVRAM}_{\text{pre-victim}} - \text{FreeVRAM}_{\text{probe-start}} \ge 0.8 \times \text{Size}_{\text{victim}}$$

*Observed Telemetry on Tesla T4:*
* $\text{FreeVRAM}_{\text{pre-victim}} = 14,705.81\text{ MiB}$
* $\text{FreeVRAM}_{\text{probe-start}} = 13,579.81\text{ MiB}$
* $\Delta_{\text{victim}} = 1,126.00\text{ MiB}$ ($> 0.8 \times 1024\text{ MiB} = 819.2\text{ MiB}$, VALID).
* Probe subsequently allocated $13,516.00\text{ MiB}$, reducing free VRAM to $63.81\text{ MiB}$.
