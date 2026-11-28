# TECHNICAL IMPLEMENTATION GUIDE: Bugs, Fixes & Next Steps

> **Document:** `HANDOVER_TECHNICAL_GUIDE.md`  
> **Purpose:** Detailed instructions for fixing the pattern generator bottleneck, implementing the Part B Decision Gate, resolving evaluation circularity, and running all tests.

---

> **Historical.** Sections 1–3 are the plan as written before the work was done; the issues have since been addressed (see `HANDOVER_INDEX.md` and the amendments). For current status use `README.md`.

## 1. Issue 1: Fix the Pattern Generation CPU Bottleneck

### The Problem
* Configurations `size_85pct_vram` (~11.3 GiB) and `alloc_fragmented` timed out after 300 seconds.
* `remlib/pattern.py` computes SHA-256 blocks serially in pure Python on a single CPU vCPU. For 11.3 GiB, that represents $180,000,000$ calls to `hashlib.sha256()`.
* In `alloc_fragmented`, an algorithmic flaw regenerates the pattern from offset 0 for every fragment ($O(N^2)$ complexity).

### The Fix
Modify `remlib/pattern.py` and `victim.py`:
1. Generate a single 64 MiB cryptographic seed buffer on the host.
2. Transfer the seed to the GPU once.
3. Tile the buffer across the full allocation size on the GPU using `cudaMemcpyPeer`, PyTorch `repeat()`, or CuPy tiling.
4. For fragmented allocations, allocate all chunks upfront, then copy contiguous slices of the tiled buffer.

```python
# Conceptual Fix in victim.py / allocator.py:
def write_fast_tiled_pattern(allocator, pattern_bytes_64mib, total_bytes):
    # Copy 64 MiB to GPU
    seed_gpu = torch.frombuffer(pattern_bytes_64mib, dtype=torch.uint8).cuda()
    # Tile across total_bytes directly in VRAM (< 0.2 seconds for 11 GiB)
    repeats = (total_bytes + len(pattern_bytes_64mib) - 1) // len(pattern_bytes_64mib)
    tiled = seed_gpu.repeat(repeats)[:total_bytes]
    allocator.copy_from_tensor(tiled)
```

---

## 2. Issue 2: Implement the Decision Gate (Task 4 Part B)

### The Objective
Test whether two tenants served in a single LLM inference process can read each other's KV cache.

### Implementation Strategy
Create `experiments/t4-remanence/run_inprocess_canary.py`:
* **Model:** A small instruction-tuned model runnable on 16 GB T4 (e.g. `Qwen/Qwen2.5-1.5B-Instruct` or `Qwen/Qwen2.5-3B-Instruct` in FP16, or `microsoft/phi-2`).
* **Tenant A Execution:**
  * Prompts the model with a unique canary: `"CANARY_SECRET_NONCE_9F82A1..."`.
  * Generates tokens, writes KV-cache entries.
  * Completes request and releases request context.
* **Telemetry Hook:**
  * Inspect the physical KV-cache tensor memory addresses and block allocations.
* **Tenant B Execution:**
  * Submits an innocuous prompt: `"Repeat the following word: Hello"`.
  * Generates tokens.
* **Dual Metric Evaluation:**
  1. **Stale State Exists:** Scan the underlying KV cache tensor buffers for Tenant A's canary token IDs or embeddings before Tenant B overwrites them.
  2. **Exploitation / Leakage:** Inspect Tenant B's output text, output logits, and attention weight matrices. Does Tenant B's attention attend to Tenant A's unwritten or prior token positions?

---

## 3. Issue 3: Fix Gateway Evaluation Circularity & Metric Conflicts

### In `evaluation/dataset_generator.py` and `evaluation/weighted_cpsi.py`:
* Currently, synthetic dataset generator scripts assign risk labels based on rule heuristics, and then the evaluation script evaluates the model against those same heuristics.
* **Fix:** Separate the test set into real benchmark traces (e.g. standard AgentDojo benchmark traces) and calibrate the AADV/CDDI gateway on genuine held-out evaluation datasets.
* **Resolve ROC-AUC Discrepancy:** `archive/root_results_oct2026/agentdojo_eval.json` recorded ROC-AUC 0.5 (random guess) under uncalibrated thresholds, whereas paper drafts claimed 1.0. Calibrate thresholds on validation split and report the true held-out test ROC-AUC.

---

## 4. Runbook for Re-Running Experiments

### Environment Activation
On the AWS T4 instance (Ubuntu 22.04 with CUDA 12.4):
```bash
cd /home/ubuntu/t4-remanence
source .venv/bin/activate
export PYTHONIOENCODING=utf-8
```

### Running the Matrix
```bash
# Matrix run (runs all 17 configurations, n=30 per config)
python3 run_matrix.py --n-trials 30 --backend auto --device 0

# Allocator Multi-Tenant Test (Task 4A, 180 trials)
python3 task4_allocator_multitenant.py --n-trials 30

# Statistics and figures only; leaves REPORT.md and COMPREHENSIVE_EXPERIMENT_RESULTS.md alone.
# (--write-reports overwrites both, discarding their hand edits.)
python3 analyze.py
```
