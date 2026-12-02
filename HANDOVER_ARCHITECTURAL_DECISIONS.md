# ARCHITECTURAL DECISIONS & STRATEGY: From Pod Scrubbing to Isolation Boundaries

> **Document:** `HANDOVER_ARCHITECTURAL_DECISIONS.md`  
> **Purpose:** Documents the rationale behind major project pivots, discarded paths, and the current academic & engineering thesis.

---

## 1. The Pivot: Why Option C Was Chosen

During the project lifecycle, three potential paths emerged based on empirical results:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                             PROPOSED OPTIONS                                │
├──────────────────────────┬──────────────────────────┬───────────────────────┤
│ Option A: Pod Scrubber   │ Option B: CPSI Cascade   │ Option C: Boundary    │
│ (Kubernetes Controller)  │ (Cross-Plane Metric)     │ (Boundary + Gateway)  │
├──────────────────────────┼──────────────────────────┼───────────────────────┤
│ Build K8s admission      │ Keep theoretical paper   │ Empirical study of    │
│ controller to zero VRAM  │ thesis linking agent-    │ where isolation holds │
│ upon Pod termination.    │ plane tool calls to      │ (driver level) vs     │
│                          │ infrastructure VRAM.     │ breaks (in-process).  │
├──────────────────────────┼──────────────────────────┼───────────────────────┤
│ ❌ REJECTED              │ ❌ REJECTED              │ ✅ ADOPTED            │
│ Data shows modern driver │ Evaluation is circular;  │ Academically sound;   │
│ already zeros on exit;   │ infrastructure score     │ honest negative result│
│ mitigation solves a      │ is 0.0, collapsing the   │ on cross-process +    │
│ non-existent problem.    │ mathematical cascade.    │ real in-process leak. │
└──────────────────────────┴──────────────────────────┴───────────────────────┘
```

### Why Option A Was Rejected
Option A planned to build a Kubernetes Admission Controller / DaemonSet that invoked `cudaMemset` on GPU devices whenever a pod completed or terminated.
* **Empirical Reality:** In 480 valid cross-process trials (420 October, 60 November rerun) across clean termination, uncaught `SIGKILL`, and context-leak teardown (`no_destroy`), zero bytes of data were recovered across processes. On 90 guaranteed-overlap trials, the upper bound on leak probability was $\le 3.3\%$.
* **Defense Vulnerability:** If evaluated or defended in front of an academic committee, the question *"What attack does your controller mitigate that the NVIDIA driver does not already prevent?"* has the answer *"None"*. Building and benchmarking a fix for an unobservable bug is academically indefensible.

### Why Option B Was Rejected
Option B attempted to salvage the "Cross-Plane Security Index" (CPSI) which multiplied Agent Plane threat scores by Infrastructure Plane leakage rates ($S_{\text{cascade}} = S_{\text{agent}} \times S_{\text{infra}}$).
* **Flaw 1 (Empirical):** Because $S_{\text{infra}} = 0$ on all tested modern hardware, the cascading product collapses to zero.
* **Flaw 2 (Methodological):** The evaluation in `evaluation/dataset_generator.py` derived test scores from the exact same heuristics used to generate labels, resulting in circular evaluation.

### Why Option C Is Scientifically Strong
Option C treats the empirical findings as the primary contribution:
1. **Establishes the True Boundary:** Identifies that modern GPU security holds at the **process boundary**, but collapses at the **in-process thread/allocator boundary**.
2. **Actionable for Multi-Tenant Serving:** Modern LLM inference engines (vLLM, HuggingFace TGI, Triton) intentionally multiplex requests into a single process. Exposing that user-space allocators retain 100% of tenant patterns identifies the true attack surface for AI infrastructure.
3. **Decouples the Agent Gateway:** The MCP Security Gateway (Layer 2) stands on its own merits as an agentic prompt-injection filter without requiring an artificial cascade to the physical GPU.

---

## 2. Mathematical Formalism: Overlap & Statistical Bounds

### Geometric Sampling Limitations of Fixed-Size Probes
On an AWS Tesla T4 with $13,616\text{ MiB}$ ($\approx 13.3\text{ GiB}$) free VRAM:
* When a victim process allocates and frees $1\text{ GiB}$ ($1,024\text{ MiB}$), and a probe allocates a fixed $1\text{ GiB}$, the probability that the probe samples any specific page under uniform random placement is:
  $$p_{\text{overlap}} \approx \frac{1024}{13616} \approx 7.52\%$$
* Across $n = 30$ independent trials, the probability that a fixed-size probe completely misses the victim's physical pages is:
  $$P(\text{zero overlap in 30 trials}) = (1 - 0.0752)^{30} \approx (0.9248)^{30} \approx 9.32\%$$
* **Consequence (Codified in Amendment 002):** Because $9.32\% > 5\%$, observing 0 detections in 30 fixed-size trials cannot reject the null hypothesis at the $\alpha = 0.05$ confidence level. Fixed-size configurations must be labeled as **Weak Evidence**.

### Guaranteed Overlap Configurations
* When the probe allocates `all_free` VRAM ($\approx 13,552\text{ MiB}$, leaving a $64\text{ MiB}$ CUDA driver margin), physical page coverage is $>99.5\%$.
* In our matrix, 3 configurations utilized `all_free` probes post-exit:
  1. `probe_all_free_vram` ($n = 30$)
  2. `exit_sigkill_all_free` ($n = 30$)
  3. `exit_no_destroy_all_free` ($n = 30$)
* **Pooled Upper Bound:** Across $N = 90$ composite guaranteed-overlap trials with 0 detections, the Rule-of-Three 95% upper bound on cross-process leakage is:
  $$\text{Upper Bound} \le \frac{3}{N} = \frac{3}{90} \approx \mathbf{3.33\%} \quad (\text{Wilson 95\% CI: } [0.000, 0.040])$$

---

## 3. The Decision Gate: Task 4 Part B

The remaining research question centers on in-process exploitation:

```
                      [In-Process Multi-Tenancy]
                                  │
                  Task 4A: PyTorch Allocator Test
                (180 Trials, 100% Pattern Recovery)
                                  │
                                  ▼
                    [Task 4B: Decision Gate]
         Can Tenant B read Tenant A's unwritten KV cache?
                                  │
                 ┌────────────────┴────────────────┐
                 ▼                                 ▼
           [Outcome: YES]                    [Outcome: NO]
                 │                                 │
   • Real vulnerability found!       • Rigorous negative result.
   • Build tenant-scoped allocator   • Report that attention masks
     or per-request zero-on-free.      neutralize unwritten blocks.
   • Benchmark Locust overhead.      • Document process boundary as
   • Classical "Break, Fix,          the authoritative security
     Measure" top-tier paper.          perimeter.
```
