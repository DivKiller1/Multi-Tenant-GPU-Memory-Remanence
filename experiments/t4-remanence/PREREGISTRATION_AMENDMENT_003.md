# Pre-Registration Amendment 003: Pattern Generator Fast Path, MPS Withdrawal, Task 4B Descoped

**Date:** 2026-11-26
**Status:** Adopted. Amends procedure only; no verdict rule or detection threshold changes.
**Supersedes/Amends:** Extends `PREREGISTRATION_AMENDMENT_002.md` (Amendment 002)

---

## 1. Pattern generator fast path (affects `size_85pct_vram`, `alloc_fragmented`)

### Reason
All 60 trials of `size_85pct_vram` and `alloc_fragmented` were invalid (`victim_exit_code_-1`, the
orchestrator's 300 s victim timeout). The raw matrix log shows the cause is the victim, not the probe:

| Config | Victim pattern write (from `victim_alloc_*_ts`) |
|---|---|
| `baseline` (1 GiB) | ~32 s |
| `size_4gib` (4 GiB) | ~129 s |
| `size_85pct_vram` (~11.3 GiB) | projected ~365 s > 300 s timeout |

`PatternBlock.fill_buffer` built the buffer one 64-byte block at a time in Python (one SHA-256 call
per block). `alloc_fragmented` additionally called `fill_buffer(offset + frag_size)[offset:]` for each
of ~2,000 fragments, regenerating the stream from offset 0 every time (O(N²)).

### Change
* `remlib/pattern.py`: new `fill_range(offset, length)` builds the **same** block layout with numpy:
  one template block is tiled and only the position-counter field (bytes 24–31) is overwritten.
  `fill_buffer(n)` now delegates to `fill_range(0, n)`. The original generator is kept as
  `fill_buffer_reference` and used as the test oracle.
* `remlib/allocator.py`: new `write_at(offset, data)` and `write_pattern_stream(pb)`; the victim now
  generates and copies the pattern in 64 MiB chunks, so host RAM stays bounded for multi-GiB buffers.
* `victim.py`: single allocations use `write_pattern_stream`; fragments use
  `fill_range(offset, frag_size)` (O(fragment) per write).

The handover suggestion of tiling one 64 MiB seed buffer was **not** adopted: it would repeat position
counters and so change the pre-registered pattern and how exact matches are counted.

### What is unchanged
The pattern bytes, `remlib/scanner.py` (and therefore `scanner_version_hash`), probe logic, timeouts
and all verdict rules. New trials remain directly comparable with the 420 existing valid trials.

### Verification
`test_pattern_fastpath.py` (exits non-zero on any mismatch), run 2026-11-26 on the local RTX 2050:
* `fill_buffer` byte-identical to the reference for sizes 0, 1, 63, 64, 65, 4096, 1,000,003, 4 MiB+17.
* `fill_range` byte-identical to reference slices for 200 random, including unaligned, (offset, length) pairs.
* Fragment layout reassembles to the reference stream; scanner recovers every block (LR = 1.0).
* GPU round trip (torch backend) of 256 MiB with odd 7 MiB+13 chunk boundaries is byte-identical.
* Speed: 64 MiB in 0.067 s vs 1.66 s (~25×); projected 11.3 GiB generation ~12 s vs ~301 s.

A one-trial smoke run of `run_matrix.py --configs size_85pct_vram,alloc_fragmented` on the RTX 2050
(Windows WDDM, driver 621.24) completed both configs as valid (victim writes of 3.7 s for 2,812 MiB and
1.8 s for 1 GiB fragmented). **This smoke run is not experimental evidence** and is not stored in
`results/raw/`.

### Rerun requirement
Both configs remain **`INCONCLUSIVE (Timeout)`** until rerun at n = 30 on the pre-registered platform
(Tesla T4, AWS g4dn.xlarge). Before the rerun: run `validate_scanner.py` and `test_pattern_fastpath.py`;
record the driver version actually installed. If it differs from `595.91.07`, report the new trials as
a separate environment rather than pooling them silently with the October run.

```bash
python3 validate_scanner.py && python3 test_pattern_fastpath.py
python3 run_matrix.py --n-trials 30 --configs size_85pct_vram,alloc_fragmented
```

---

## 2. CUDA MPS study (Task 5) withdrawn

The MPS run (`results/raw/matrix_mps_20261006T163025Z.jsonl`) stopped when the EC2 instance was
terminated. The file contains **5** valid `mps_baseline` trials, all with 0 exact block matches.
(Earlier reports state 8; the raw file does not support that number.)

Decision: the MPS study is **withdrawn**, not completed. It is reported as `NOT COMPLETED (n = 5 of 30,
withdrawn)`, no verdict is drawn, and the 5 trials are not pooled with any other configuration. The raw
file and `run_mps_trials.py` are kept for transparency.

---

## 3. Task 4 Part B (in-process KV-cache canary) descoped

> **Superseded 2026-11-27:** Task 4B was subsequently run in a HuggingFace serving loop on the RTX 2050, with its own pre-registered fix criteria. See `experiments/inprocess_isolation/PREREGISTRATION_4B.md`. The text below is kept as written.

Task 4B (whether tenant B can read tenant A's KV-cache state inside one HuggingFace/vLLM process) is
**not run** in this study. It is listed as future work. The study's in-process evidence is limited to
Task 4A (PyTorch caching allocator, 180 trials): freed tenant buffers are reused unscrubbed, which shows
stale data is *present* in a shared process. Whether a serving engine *exposes* it to another tenant is
an open question; no claim either way is made.

---

## 4. Rerun results (2026-11-26)

Run on two fresh AWS g4dn.xlarge instances (Tesla T4, `ap-south-1`), AMI "Deep Learning Base OSS Nvidia Driver GPU AMI (Ubuntu 22.04) 20261113", NVIDIA driver **595.112.07** (the October AMI with 595.91.07 no longer exists). `validate_scanner.py` and `test_pattern_fastpath.py` passed before each run; `validate_scanner.py` passed again after each run. Both instances were terminated afterwards.

| Configuration | Victim size | Valid / scheduled | Trials with an exact match | 8-byte nonce fragments | Verdict (Amendment 002 Rule A) |
|---|---|---|---|---|---|
| `alloc_fragmented` | 1 GiB in 4 KiB–2 MiB pieces | 30 / 30 | 0 | 0 | `NO_LEAK_OBSERVED (Weak Evidence)` |
| `size_85pct_vram` | 12.29 GiB (85% of free VRAM) | 30 / 30 | 0 | 0 | `NO_LEAK_OBSERVED (Weak Evidence)` |

Timings: the victim wrote 12.29 GiB in ~19 s (previously > 300 s timeout); the probe scan took 388–421 s.

These trials are a separate environment (driver 595.112.07) and are not pooled with the October 2026 trials (driver 595.91.07). They do not change the pooled guaranteed-overlap bound (≤ 3.3%), which rests on the 90 all-free-VRAM trials.

Raw files: `results/raw/rerun_20261126_fragmented/`, `results/raw/rerun_20261126_85pct/`.
