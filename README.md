# Where GPU Isolation Holds and Where It Breaks
## An Empirical Isolation-Boundary Study of Multi-Tenant AI Inference, with an Agent Tool-Call Gateway

[![Status](https://img.shields.io/badge/Status-Study%20complete-success.svg)]()
[![Hardware](https://img.shields.io/badge/Hardware-NVIDIA%20Tesla%20T4%20(AWS%20g4dn.xlarge)-blue.svg)]()
[![License](https://img.shields.io/badge/License-Apache%202.0-lightgrey.svg)]()

This repository holds a pre-registered study of GPU memory remanence between AI-inference tenants, the experiment harness and raw data behind it, and a tool-call security gateway for AI agents.

---

## 1. Summary

The project began by assuming that GPU memory leaks between Kubernetes tenants when a pod ends, and planned a scrubbing admission controller to fix it. The measurements did not support that assumption, so the project was reframed (see [`HANDOVER_ARCHITECTURAL_DECISIONS.md`](HANDOVER_ARCHITECTURAL_DECISIONS.md)) as a study of **where the isolation boundary actually is**.

### Findings

| Boundary | Result | Evidence |
|---|---|---|
| **Between processes** (pod / container / process teardown) | **Holds.** 0 bytes recovered in 480 valid cross-process trials (420 in the October matrix, 60 in the November rerun) on a Tesla T4 (driver 595.91.07). In the 90 trials where the probe was guaranteed to overlap the freed memory, the 95% upper bound on the leak rate is **≤ 3.3%** (Rule of Three). With both processes running through **CUDA MPS** (driver 595.112.07): 0 matches in 90 trials (≤ 5.0% over the 60 full-coverage ones; clients ran one after another). | `experiments/t4-remanence/` |
| **Inside one process** (several tenants served by one PyTorch / inference-engine process) | **Breaks at the allocator.** PyTorch's caching allocator hands freed buffers to the next request unscrubbed: **100% of the previous tenant's pattern recovered** (LR = 1.000) for same-size, smaller-size and LIFO-ordered reuse; 0% when the new request is larger (fresh, zeroed pages). | 180 trials, Task 4A |
| **Inside an LLM serving loop** (Qwen2.5-0.5B, one process, two tenants) | **Leaks to co-resident code.** A plugin reading an uninitialised buffer recovered the previous tenant's prompt as text in **30/30** trials, also after `torch.cuda.empty_cache()`. Normal generation for the next tenant was unaffected (90/90 bit-identical). **TenantIsolation** (scrub freed memory on each tenant switch) cut leaks to **0/30** at ~1.4 ms per request. | `experiments/inprocess_isolation/` |
| **Alternative fix: per-tenant memory pools** | **Also 0 leaks** in every test, no per-request zeroing; costs memory instead (+26 MiB per active tenant vs flat 6 MiB with scrubbing). | `tenant_pools.py` |
| **Three further in-process tests** (28 Nov) | The prompt can be **rebuilt from leaked KV values alone** (30/30; control 0/30; TenantIsolation 0/30). PyTorch's built-in **fill-on-empty** stops a `torch.empty` plugin (0/30) but not one that reads the allocator directly (30/30); TenantIsolation stops both; fill costs ~20-25% request time. A **static KV cache** reset at the start of the next request keeps the previous tenant's data in live memory (30/30, also with TenantIsolation); reset at the end of the request: 0/30. Criteria committed before the runs | `experiments/inprocess_isolation/PREREGISTRATION_{KVINV,FILL,LIVE}.md` |
| **Inside vLLM's paged KV cache** (Tesla T4, vLLM 0.6.3) | **Persists across requests.** Part of the previous tenant's KV data survived the next tenant's request in **30/30** trials (32% of its blocks); zeroing freed blocks: **0/30**, ~1% throughput cost. Under concurrent batching, ~58% of a finished tenant's KV values remained one step later; a hook in vLLM's block manager cut this to the 0.5% noise floor with no measurable throughput cost and identical outputs. | `experiments/inprocess_isolation/results/vllm_t4/` |
| **vLLM prefix-cache timing channel** (any API client) | **Shared cache leaks via timing.** An attacker timing 10 candidates identified another tenant's document in **30/30** trials (20.6 vs 30.2 ms). A **per-tenant cache salt** cut this to **5/30** (chance) while each tenant's own cache still works. | `vllm_prefix_timing.py` |

The cross-process result is scoped to the tested driver, kernel and GPU. It is not a claim about all NVIDIA hardware, and certainly not about other vendors (see LeftoverLocals in [`THREAT_MODEL.md`](THREAT_MODEL.md)).

### Agent tool-call gateway (secondary contribution)
The gateway (`gateway/`) checks every tool call against an identity and privilege policy (AADV/CDDI), a pre-execution cost model (PERAI) and an output scanner (RVS). An audit on 2026-11-26 ([`evaluation/EVALUATION_VALIDITY_AUDIT.md`](evaluation/EVALUATION_VALIDITY_AUDIT.md)) found **label leakage** behind several earlier headline numbers. The internal ROC-AUC 0.8741, AgentDojo ROC-AUC 1.0 / 100% recall, and "58 unique cross-plane preventions" are withdrawn. On a label-blind AgentDojo re-evaluation, the gateway cannot tell whether an injection is present (ROC-AUC 0.515). It flags 91% of *successful* attacks, but also 56% of benign tasks, because its only active signal is "the agent called a write-type tool". A redesign that plans a **per-task tool policy** from the user's request alone (rules committed before evaluation) keeps most of the protection while blocking far fewer benign tasks: in strict mode, 88.4% of successful attacks blocked against 34.0% of benign tasks (fixed grant: 91.3% / 55.7%). Adding **argument provenance** (a recipient may come from earlier tool data with no injection-style text around it) reaches **86.2% / 16.5%**, meeting the target of ≥85% / ≤20%. Against an attacker who avoids the instruction-like wording provenance looks for, it falls to 70.1% (simulated worst case), close to the plain per-task policy's 67.9%; on InjecAgent with the rules unchanged and only tool names converted, it blocked 94.3% of attacker calls and 5.9% of users' own calls. The policy now runs in an HTTP service (`gateway/service.py`) with per-tenant API keys, server-side privileges and one session per task; replaying all 6,872 AgentDojo episodes through it gives identical decisions. See [`gateway/README.md`](gateway/README.md).

---

## 2. Key Numbers

| Dimension | Value | Source |
|---|---|---|
| Cross-process trials (valid) | 480 cross-process (420 October + 60 November rerun) + 30 intra-process controls; October scheduled 510 | `results/raw/matrix_20261005T083343Z.jsonl` |
| Cross-process exact pattern matches | **0** in all 14 completed cross-process configurations | same |
| Guaranteed-overlap bound (n = 90 pooled) | **≤ 3.3%** (Wilson 95% CI [0.000, 0.040]) | Amendment 002 |
| Fixed-size probe configurations | 0/30 each, *weak evidence* (≈ 9.6% chance a 1 GiB probe never overlaps in 30 trials) (Amendment 002 states 9.3%, an arithmetic slip) | Amendment 002 |
| Intra-process control `same_process_reuse` | LR = 1.000 (16,777,216 blocks per trial, 30/30) | matrix log |
| PyTorch allocator multi-tenancy (Task 4A) | 150/150 reuse trials LR = 1.000; 30/30 larger-request trials LR = 0.000 | `results/raw/task4_allocator_20261006T151854Z.jsonl` |
| `size_85pct_vram`, `alloc_fragmented` | Oct: 60 timeouts. After the generator fix, Nov rerun (driver 595.112.07): 30/30 valid each, 0 matches (weak evidence; reported separately) | Amendment 003 §1, §4 |
| CUDA MPS study (Nov 2026, driver 595.112.07) | 90/90 valid, 0 matches; full-coverage probe 0/60 (≤ 5.0%, Wilson 95% CI [0.000, 0.060]); sequential clients. The 5-trial October attempt was withdrawn | Amendment 004 |
| Spot checks, other GPUs | A100 PCIe-40GB (2 runs), RTX 4090 (1 run), RTX 2050 local pilot: LR = 0 (single runs, not n = 30 studies) | `archive/PROGRESS_TRACKER.md` |
| Gateway, AgentDojo label-blind | ROC-AUC 0.515 (injection present), 0.676 (injection succeeded); FPR 55.7% | `external_validation/results/label_blind_agentdojo.json` |
| Gateway, vLLM real workload (timing CDDI) | FPR 1.53%; sweep-probe TPR 42.5% (5 q) / 77.5% (10 q); burst & oracle 0% | `experiments/real_workload/` |
| Gateway per-call overhead | mean 0.0860 ms, P99 0.4494 ms (single client) | `evaluation/benchmark_overhead.py` |

---

## 3. Repository Layout

```
Multi-Tenant-GPU-Memory-Remanence/
├── README.md                     # This file
├── THREAT_MODEL.md               # Trust boundaries, literature, limitations
├── HANDOVER_*.md                 # Handover set: brief, decisions, experiment reference, technical guide
├── Project docs/01..07           # Capstone documentation set
├── experiments/
│   ├── t4-remanence/             # Pre-registered GPU remanence study (primary contribution)
│   │   ├── PREREGISTRATION*.md   # Original plan + Amendments 001-003
│   │   ├── REPORT.md             # Scientific report
│   │   ├── remlib/               # Pattern generator, scanner, raw allocator
│   │   ├── victim.py, probe.py, run_matrix.py
│   │   ├── task4_allocator_multitenant.py   # In-process allocator study (Task 4A)
│   │   ├── test_pattern_fastpath.py         # Equivalence test for Amendment 003
│   │   └── results/raw/          # Immutable raw JSON/JSONL logs
│   ├── gpu-baseline/             # Early bare-metal runs (Sept 2026)
│   └── real_workload/            # vLLM serving evaluation of timing-CDDI (RTX 4090)
├── gateway/                      # Agent tool-call gateway (AADV/CDDI, PERAI, RVS)
├── evaluation/                   # Gateway evaluation; EVALUATION_VALIDITY_AUDIT.md
├── external_validation/          # AgentDojo; run_label_blind_agentdojo.py is canonical
├── crossplane/, gateway/admission_gate.py, gateway/cpsi.py
│                                 # Earlier admission-gate / CPSI prototype (retained, not a claimed contribution)
├── deployment/                   # Docker & Kubernetes manifests
├── paper/draft.md                # Paper draft
├── dashboard/                    # Results dashboard (gpu_tenant_isolation.html)
└── archive/                      # Superseded CPSI-era material (see archive/README.md)
```

---

## 4. Reproducing

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r experiments/t4-remanence/requirements.txt

cd experiments/t4-remanence
python validate_scanner.py                 # scanner positive/negative controls; must pass first
python test_pattern_fastpath.py            # pattern generator equivalence (Amendment 003)
python run_matrix.py --n-trials 30         # cross-process matrix (Linux + NVIDIA GPU)
python task4_allocator_multitenant.py --n-trials 30
python analyze.py                          # statistics, figures, aggregated_stats.json (October files)
# REPORT.md and COMPREHENSIVE_EXPERIMENT_RESULTS.md carry hand edits; analyze.py leaves them
# alone unless you pass --write-reports, which overwrites both.
```

Gateway, label-blind AgentDojo evaluation (needs the AgentDojo run traces; the clone command is in the script's docstring):
```bash
python external_validation/run_label_blind_agentdojo.py --runs-dir <agentdojo>/runs/gpt-4o-2024-05-13
```

---

## 5. Open Work

1. Package TenantIsolation and the vLLM hook as an installable library.
2. Repeat the in-process tests with a larger model on a datacenter GPU.
3. CUDA MPS with victim and attacker alive at the same time (the completed study ran them one after another).

---

## 6. Team

- **Team members:** Pranav R Nair, Divyanshu Gaur, Sarthak Kamboj, Raghav Sharma
- **Faculty mentor:** Dr. Bhavana Kaushik, Department of Computer Science & Engineering
- **Capstone type:** Major Capstone Project (B.Tech CSE)
