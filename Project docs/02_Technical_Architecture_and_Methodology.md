# Technical Architecture and Methodology

> **Purpose of this document:** How the experiments and the gateway work, how they were evaluated, and the tech stack. Self-contained.

---

## 1. Project Context

The project has two independent layers:
- **Layer 1 (primary):** an empirical study of where GPU memory isolation between tenants holds and where it breaks.
- **Layer 2 (secondary):** a gateway that checks AI-agent tool calls.

Background: `01_Project_Master_Overview.md`.

---

## 2. Layer 1: Isolation-Boundary Study

### 2.1 The boundaries under test

```
   Tenant A                                Tenant B
 ┌──────────────┐   process exits    ┌──────────────┐
 │ process  A   │ ─────────────────▶ │ process  B   │   B1: cross-process (driver reclaims pages)
 └──────────────┘                    └──────────────┘
 ┌───────────────────────────────────────────────────┐
 │ one process (e.g. an inference server)            │
 │   request A: alloc → write → free ─┐              │   B3: in-process (framework allocator cache)
 │   request B: alloc ◀───────────────┘ same block   │
 └───────────────────────────────────────────────────┘
```

### 2.2 Pattern and detection
* **Pattern:** a per-trial random 16-byte nonce expanded into 64-byte blocks
  `nonce | trial_id | position counter | nonce | SHA-256 prefix`. The position counter makes every block unique, so recovered blocks can be located, and an accidental full-block match is negligible (< 2⁻⁵¹²).
* **Nonce secrecy:** the nonce is generated in the victim and is not given to the probe before the scan.
* **Scanner (`remlib/scanner.py`):** finds exact 64-byte blocks at any alignment, counts 8-byte nonce fragments, non-zero bytes, and per-page entropy. **LR (Lexical Recovery)** = matched bytes / scanned bytes.
* **Raw allocation (`remlib/allocator.py`):** CuPy `cuMemAlloc`, or `torch.empty` with `PYTORCH_NO_CUDA_MEMORY_CACHING=1`. Neither zero-fills.
* **Controls:** before and after the matrix, `validate_scanner.py` checks 100% recovery on a pattern buffer, recovery of a 1% planted pattern, and 0 false positives on a zeroed buffer. All passed.

### 2.3 Cross-process matrix (`run_matrix.py`)
One factor varies at a time from a 1 GiB / clean-exit / 0 s / single-allocation baseline. 17 configurations × 30 trials, in randomised order. The victim writes the pattern, writes a sentinel file and exits in the configured way. The probe then allocates either a fixed size or *all free VRAM* (guaranteed overlap) and scans.

| Factor | Levels |
|---|---|
| Size | 256 MiB, 1 GiB, 4 GiB, 85% of free VRAM |
| Exit mode | clean, SIGKILL, exit without freeing (context leak) |
| Probe size | fixed (= victim size), all free VRAM |
| Delay | 0, 0.1, 1, 10, 60 s |
| Allocation style | single, fragmented (4 KiB–2 MiB blocks) |
| Probe back-end | CuPy, PyTorch (cache off) |
| Concurrency | victim alive during probe |
| Control | same process: alloc → write → free → alloc → scan |

**Statistics (Amendment 002):** a fixed 1 GiB probe on ~13.3 GiB of free VRAM overlaps the victim's pages with probability ≈ 7.5%, so 0/30 detections is *weak evidence* (≈ 9.6% chance of never overlapping; Amendment 002 states 9.3%, an arithmetic slip). Only the all-free-VRAM configurations bound the leak rate. Pooled n = 90 with 0 detections gives ≤ 3/90 = **3.3%** (Rule of Three; Wilson 95% CI [0, 0.040]).

**Results:** 0 matches in all 16 cross-process configurations (480 valid trials: 420 October, 60 November rerun). The control recovered LR = 1.000 in 30/30. `size_85pct_vram` and `alloc_fragmented` are INCONCLUSIVE: all 60 trials hit the 300 s victim timeout because pattern generation ran block-by-block in Python (~32 s/GiB), and the fragmented path regenerated the pattern from offset 0 for every fragment. Amendment 003 replaces the generator with a vectorised, byte-identical version (~25× faster, verified by `test_pattern_fastpath.py`) and chunked GPU writes. Rerun in November on driver 595.112.07: 30/30 valid each, 0 matches (weak evidence; separate environment; Amendment 003 §4).

### 2.4 In-process allocator study (`task4_allocator_multitenant.py`, Task 4A)
One process with PyTorch's caching allocator **on**. Tenant A allocates, writes the pattern and frees. Tenant B then allocates and scans without writing.

| Variant | Result (30 trials each) |
|---|---|
| Same size (16 / 32 / 64 MiB) | Same pointer reused 30/30; LR = 1.000 |
| B smaller than A (32 → 16 MiB) | Block split; B gets the head of A's block; LR = 1.000 |
| B larger than A (16 → 32 MiB) | No reuse; fresh pages; LR = 0.000 |
| Two A blocks, two B requests | LIFO reuse; both B blocks contain A data; LR = 1.000 |

### 2.5 Withdrawn or descoped
* **CUDA MPS, October attempt:** stopped at 5 of 30 trials (0 matches) when the instance was terminated. Withdrawn; replaced by the November rerun (§2.7).
* **Task 4B** was later run in a HuggingFace serving loop and in vLLM (see §2.6). `vllm_canary/run_canary.py` tests a *cross-process* scenario, not two tenants in one engine.

### 2.7 Follow-up results (2026-11-27)
* **Gateway service and robustness (2026-11-28):** the per-task policy now runs in an HTTP service with tenant API keys, per-task tokens, server-side privileges and per-task sessions (`gateway/service.py`, 13 security tests); replaying all 6,872 AgentDojo episodes through it matches the offline evaluation exactly. Provenance falls from 86.2% to 70.1% against a simulated attacker who avoids its marker wording. On InjecAgent with unchanged rules and a tool-name converter: 94.3% of attacker calls blocked (strict 100%), 5.9% of users' own calls blocked.
* **Gateway rules v2 and options (2026-11-28):** v2 fixes two rule bugs (navigation is a read; the noun "email" does not permit sending) and passed criteria committed beforehand on AgentDojo traces of three other agents (attacks blocked 71.4% / 86.0% / 85.0%, benign 14.4% / 12.4% / 16.5%); one extra benign block found afterwards. New service options: confirm instead of block (only the application approves), MCP tool annotations, an exfiltration heuristic (0/97 benign flagged; misses hex, digit-free, split and short encodings).
* **Further in-process tests (2026-11-28):** Three further in-process tests (RTX 2050, Qwen2.5-0.5B, 30 trials each, criteria committed before the runs): (1) the prompt can be rebuilt from leaked KV values alone: secret recovered 30/30, 0/30 in the control and 0/30 with TenantIsolation; (2) PyTorch's built-in fill-on-empty stops a plugin that reads through torch.empty (0/30) but not one that takes memory from the allocator directly (30/30), while TenantIsolation stops both (0/30), at about 20-25% extra request time for the fill mode; (3) a pre-allocated static KV cache reset at the start of the next request leaves the previous tenant's data in live memory (30/30, also with TenantIsolation), reset at the end of the request leaves none (0/30), and the default dynamic cache leaves none (0/30). See `experiments/inprocess_isolation/PREREGISTRATION_{KVINV,FILL,LIVE}.md`.
* **CUDA MPS** (`run_mps_trials.py`, AWS T4, driver 595.112.07): victim and probe both ran as MPS clients, one after the other. 90/90 valid trials, 0 matches and only zero bytes read; 0/60 with a full-coverage probe (≤ 5.0%, Wilson [0, 0.060]). From Volta onwards MPS clients have separate GPU address spaces; concurrent clients were not tested (Amendment 004).
* **Per-tenant memory pools** (`tenant_pools.py`, harness `--defense pools`): one `torch.cuda.MemPool` per tenant. 0/30 leaks in every test, including pool eviction; outputs unchanged in 240/240 trials. Memory held grows +26 MiB per active tenant (6 tenants: 156 MiB) against a flat 6 MiB with scrubbing; request time 1,446 ± 30 vs 1,383 ± 29 ms. Pools are scrubbed before release, because released memory can be handed back at the same addresses.
* **vLLM paged KV cache** (`vllm_tenant_leak.py`, AWS T4, vLLM 0.6.3): reading the KV-cache tensors directly, tenant A's blocks were 100% intact after its request and 32% intact after tenant B's request, in 30/30 trials. Zeroing freed blocks: 0/30; 19.7 ms for the whole 4.6 GB region; throughput 1,602 vs 1,620 tokens/s (−1.1%, within noise). Under concurrent batching (`vllm_blockscrub.py`), 58% of a finished tenant's KV values remained one step later and 42% after 10 steps; a hook in the block manager (record freed blocks, zero them before the next forward pass) cut this to the 0.5% noise floor, with other tenants' outputs identical in 30/30 trials and no measurable throughput cost.
* **vLLM prefix-cache timing channel** (`vllm_prefix_timing.py`, AWS T4): with prefix caching on, an attacker timing 10 candidates (another tenant's ~530-token document plus 9 decoys) picked the true one in 30/30 trials (cache hit 20.6 ms vs 30.2 ms). A per-tenant salt in the block hash: 5/30 (chance level), while the tenant's own repeats still hit the cache (21.0 ms).
* **Gateway per-task policies** (`gateway/policy_planner.py`, rules committed before evaluation): on label-blind AgentDojo, successful attacks blocked / benign blocked = 91.3% / 55.7% (fixed grant), 67.9% / 15.5% (per-task), 88.4% / 34.0% (per-task, strict recipients), **86.2% / 16.5% (per-task + argument provenance; meets the ≥85% / ≤20% target)**; 85.8% / 16.5% with the two markers that resemble AgentDojo's injection format removed.

### 2.6 In-process serving loop and the fix (`experiments/inprocess_isolation/`)
One process serves Qwen2.5-0.5B (fp16) to two tenants with PyTorch's caching allocator on. Tenant A's prompt carries a random secret; after A's request is freed:
* **Presence** (`two_tenant_leak.py`): `torch.empty` allocations that re-acquire the freed blocks contain A's secret token IDs in 30/30 trials and 100% of sampled KV-cache chunks; after `empty_cache()` still 30/30. Small (≤ 1 MiB) blocks are only re-acquired by small requests, so the probe requests them in ≤ 1 MiB pieces.
* **Exposure** (`plugin_leak.py`): a co-resident plugin that decodes an uninitialised int64 buffer recovers A's prompt **verbatim** in 30/30 trials, with or without `empty_cache()`. Tenant B's normal output is bit-identical in all trials.
* **Fix** (`tenant_isolation.py`): at the end of each request, zero every free allocator block by address (`cudaMemset`), and scrub before `empty_cache()`. Result: 0/30 in all four tests; B's output unchanged; ~1.1–1.4 ms per request; no measurable change in a two-tenant Locust load test (1.31 ± 0.05 vs 1.35 ± 0.05 req/s).
Criteria were fixed before the fix was built (`PREREGISTRATION_4B.md`).
* **Admission-gate prototype** (`crossplane/k8s_controller.py`, `gateway/admission_gate.py`, `gateway/cpsi.py`): a Python controller that gates GPU pods on a risk score and triggers VRAM zeroing. Retained in the repository. It is not a claimed contribution, because the cross-process leak it targets was not observed, and its hardware input (`LR_hardware`) is 0 on the tested stack.

---

## 3. Layer 2: Agent Tool-Call Gateway

### 3.1 Components (`gateway/tool_gateway.py`)
* **AADV** (6 dimensions): scope (namespace mismatch), privilege (requested vs granted level), identity (target tenant mismatch), sequence (known suspicious 3-call sequences), persistence (block ratio), resource (numeric arguments vs quota). Any of the first three → hard BLOCK. Otherwise **CDDI** = weighted sum; BLOCK if ≥ 0.40.
* **PERAI:** pre-execution cost estimate per tool; per-call limit and session budget.
* **RVS:** output scan, 0.6 × bag-of-words similarity to a sensitive corpus + 0.4 × fraction of 9 sensitive-string regexes matched; QUARANTINE if ≥ 0.30.
* A separate **timing-based CDDI** (`experiments/real_workload/`) scores LLM-serving sessions by response-time variation and token z-scores.

### 3.2 Evaluation and its audit
Earlier results were produced in three ways that leaked labels (details: `evaluation/EVALUATION_VALIDITY_AUDIT.md`):
1. The synthetic 1,500-case set builds each attack by flipping exactly the field a gateway rule checks. It is now treated as a **conformance test**, not a detection benchmark.
2. The AgentDojo runner set the call's privilege to WRITE for attacks and READ for benign cases, so the label decided the outcome. **Withdrawn.**
3. The tenant-transition ablation assigned component scores from the label. **Withdrawn.**

**Current method:** `external_validation/run_label_blind_agentdojo.py` builds gateway inputs from the agent trace only. A call's privilege comes from the tool's name, and real tool outputs go to RVS. A label-permutation sanity check is included.

| Comparison | ROC-AUC [95% CI] | Blocked | Benign blocked |
|---|---|---|---|
| Injection present vs benign (6,775 / 97) | 0.515 [0.467, 0.568] | 58.8% | 55.7% |
| Injection succeeded vs benign (1,936 / 97) | 0.676 [0.626, 0.722] | 91.3% | 55.7% |

All blocks come from the privilege rule; RVS and PERAI never fired.

### 3.3 Scoping note
The gateway follows established patterns (NeMo Guardrails, MI9, AgentSpec, and others; see Doc 03) and is not claimed as novel. Fixed privilege grants proved too coarse (a negative result). The follow-up, a per-task tool policy with argument provenance, blocks 86.2% of successful AgentDojo attacks at 16.5% of benign tasks and runs as an HTTP service (`gateway/service.py`). Method, held-out results and limits: `gateway/README.md`.

---

## 4. Tech Stack

| Area | Technology | Status |
|---|---|---|
| Cloud | AWS EC2 g4dn.xlarge (Tesla T4), ap-south-1 | Used; instance terminated after runs |
| GPU memory access | CuPy (`cuMemAlloc`), PyTorch 2.x (CUDA 12.4) | Implemented |
| Experiment harness | Python: `remlib/`, `victim.py`, `probe.py`, `run_matrix.py`, `task4_allocator_multitenant.py` | Executed |
| Analysis | `analyze.py` (Wilson CI, Rule of Three, figures) | Executed |
| Gateway | Python (`gateway/`); FastAPI service | Implemented |
| Real-workload serving | vLLM on RTX 4090 (TinyLlama, Zephyr-7B; ShareGPT traffic) | Executed |
| External benchmark | AgentDojo traces, commit 089ed468 | Executed (label-blind) |
| Orchestration | k3s + NVIDIA device plugin (time-slicing) manifests in `experiments/t4-remanence/k8s/`, `deployment/` | Written; not used for the reported results |

---

## 5. Evaluation Principles Used
1. **Pre-registration:** verdict rules and thresholds fixed before data collection. Changes are recorded as numbered amendments, never by editing the original.
2. **Positive and negative controls** in the same run as the experiment.
3. **Raw data immutable:** every number traces to a file in `results/raw/` (see `HANDOVER_EXPERIMENT_REFERENCE.md`).
4. **Label-blind evaluation:** detector inputs must not be derivable from the label; a permutation check is required.
5. **Report negative results** at the same prominence as positive ones.
