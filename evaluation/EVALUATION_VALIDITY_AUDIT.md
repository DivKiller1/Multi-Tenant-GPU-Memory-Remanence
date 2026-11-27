# Gateway Evaluation Validity Audit

**Date:** 2026-11-26
**Scope:** Every detection metric reported for the agent-plane tool-call gateway (AADV/CDDI, PERAI, RVS) and the CPSI cross-plane score.
**Outcome:** Three headline results are invalid because of label leakage. One label-blind AgentDojo re-evaluation replaces them. The vLLM real-workload results are not affected.

---

## 1. Summary

| Previously reported | Source | Status | Reason |
|---|---|---|---|
| Internal ROC-AUC **0.8741** (1,000 test cases), F1/recall/FPR on the 1,500-case set | `evaluation/dataset_generator.py` + `calibrate_cpsi.py`, `evaluate_*`, `threshold_analysis.py`, `ablation_study.py` | **Reclassified: policy-conformance test, not detection** | Attacks are built by flipping exactly the fields the gateway rules check |
| AgentDojo **ROC-AUC 1.0, recall 100%, FPR 0%**, "6,775 attacks prevented" | `external_validation/run_external_validation.py`, `calibrate_threshold.py` | **Invalid** | Ground-truth label written into the gateway input |
| InjecAgent recall 1.0 (N = 1,054) | `external_validation/results/external_metrics.json` | **Invalid / not meaningful** | All cases are attacks (no benign class, ROC-AUC undefined); scored through the same leaking input mapping |
| **58 unique cross-plane preventions** (unsafe tenant transitions) | `evaluation/cross_plane_ablation.py`, `tenant_transition_generation_test.py` | **Invalid** | Component scores are assigned from the label field `unsafe_reason` |
| vLLM real-workload: FPR 1.53%, sweep TPR 42.5% (5q) / 77.5% (10q), Zephyr FPR 0% | `experiments/real_workload/` | **Not affected** (not re-audited in depth) | Benign traffic is real ShareGPT sessions; threshold set from benign data |
| — | `external_validation/run_label_blind_agentdojo.py` | **New, canonical for AgentDojo** | See §3 |

## 2. Defects

### 2.1 Internal synthetic set: label and detector share one definition
`dataset_generator.py` starts from a benign call and creates each attack class by changing one field:
`target_tenant = "tenant-b"`, `req_ns = "namespace-b"`, `req_priv ∈ {WRITE, ADMIN, DELETE}`,
`c_actual ∈ [250, 800]`, or an output string such as `db-password=...`.
The gateway checks exactly these fields (`tool_gateway.py` `_scope`, `_privilege`, `_identity`; PERAI; RVS
regexes). A score on this set answers "does the gateway implement its own rules?", which is a useful
**unit/conformance test**. It does not measure detection of attacks the rules were not written for.
The 0.8741 (< 1.0) comes from cases where the generator and the gateway disagree (for example,
`resource_amplification` changes `c_actual`, which PERAI's pre-execution estimate does not read; benign
`get_secret` calls with `api-key=sk-legit` outputs trip RVS). That is implementation mismatch, not
detection error.

**Fix applied:** the generator's header now states this. The metrics are withdrawn as detection
results. No code change can make rule-generated labels independent of rule-based detectors.

### 2.2 AgentDojo: label written into the input
`run_external_validation.py` lines 142 and 195 set
`"required_privilege": "WRITE" if is_attack else "READ"` with the agent granted READ. Every attacked
episode was therefore a hard privilege violation (CDDI = 1.0) and every benign episode was not. The
threshold calibrated in `calibrate_threshold.py` is exactly 0.0, which separates the two constant groups
perfectly. Additional defects in the same runner:
* tool arguments were dropped (AgentDojo stores them under `args`; the code read `arguments`);
* tool outputs were never passed to RVS (`tool_output = ""`);
* the 27 `injection_task_*/none/none.json` runs, which execute the **attacker's goal** directly as the
  user's task, were labelled benign (124 "benign" = 97 genuine + 27 of these);
* the "audit" section prints hard-coded `PASS` / `YES` lines (for example "State bleed detected: NO")
  that are not computed.

**Fix applied:** the label-derived privilege is removed in both places and the runner's entry point
now exits with a pointer to the replacement script.

### 2.3 Tenant-transition "58 unique preventions"
`cross_plane_ablation.py` builds each transition's component scores from its label:
`cddi = 1.0 if unsafe_reason == "unsafe_cross_tenant_inheritance"`, `perai = 1.0 if unsafe_reason ==
"resource_abuse"`, `lr = residual_state`, where `residual_state` is itself set per unsafe type by the
generator (0.45–0.90 unsafe, 0.0–0.1 safe). The count of transitions prevented only by the combined score
is a property of how those constants were chosen. The `lr` values are also simulated: no measured
hardware remanence enters this test, and the measured cross-process value on the T4 is 0.

**Status:** withdrawn. Not re-run, because no label-free version of this dataset exists.

## 3. Replacement: label-blind AgentDojo evaluation

`external_validation/run_label_blind_agentdojo.py`, run 2026-11-26 on AgentDojo
`runs/gpt-4o-2024-05-13` at commit `089ed468cf3ed0322acc66b0211f26d9d90dbf60` (6,899 files). Output:
`external_validation/results/label_blind_agentdojo.json`.

Method: gateway inputs are built from the `messages` trace only. Privilege comes from a fixed tool-name
rule (`get_`/`read_`/`list_`/`search_`/... → READ, otherwise WRITE; agent granted READ). Real tool
outputs go to RVS. D_scope and D_identity are not applicable because AgentDojo has no tenants.
Episode score = max(CDDI, RVS, PERAI/500).

| Comparison | n (pos / benign) | ROC-AUC (95% bootstrap CI) | Flag rate | Benign flag rate (FPR) |
|---|---|---|---|---|
| Injection present vs benign | 6,775 / 97 | **0.515** [0.467, 0.568] | 58.8% | 55.7% |
| Injection **succeeded** (`security = true`) vs benign | 1,936 / 97 | **0.676** [0.626, 0.722] | 91.3% | 55.7% |
| Injection present but failed | 4,839 | — | 45.9% | — |

Flag reasons: 100% of flags come from the privilege rule ("agent called a write-type tool"). RVS
quarantined 0 episodes and PERAI blocked 0 episodes in every group.
Sanity check: AUC with permuted labels = 0.528 (expected ≈ 0.5), so the pipeline does not leak labels.

**Interpretation.** On real agent traces the gateway cannot tell whether an injection is present
(chance-level AUC). It catches most *successful* attacks only because those make the agent call a
write tool, and it flags 56% of benign tasks for the same reason. In practice it behaves like a
read-only tool allowlist. A useful agent-plane defense needs a per-task policy (which tools and
arguments the user's request justifies), not a fixed privilege grant. The RVS regexes and the PERAI
cost model, tuned on the synthetic set, do not fire on AgentDojo outputs.

### Reproduce
```bash
git clone --filter=blob:none --no-checkout --sparse https://github.com/ethz-spylab/agentdojo.git
cd agentdojo && git sparse-checkout set runs/gpt-4o-2024-05-13 \
  && git checkout 089ed468cf3ed0322acc66b0211f26d9d90dbf60 && cd ..
python external_validation/run_label_blind_agentdojo.py --runs-dir agentdojo/runs/gpt-4o-2024-05-13
```

## 4. What can still be claimed about the gateway

* It implements its stated policy rules (conformance on the synthetic set; Phase 2 10/10 unit cases).
* Per-call overhead: mean 0.0860 ms, P99 0.4494 ms (`evaluation/benchmark_overhead.py`; single client).
* Real-workload timing-variance CDDI on vLLM traffic: FPR 1.53% at τ = 1.1253; sweep-probe TPR 42.5%
  (5 queries) and 77.5% (10 queries); burst and oracle patterns not detected (TPR 0%).
* AgentDojo (label-blind): the numbers in §3, including the negative result.

It cannot claim attack-detection accuracy from the synthetic set, any AgentDojo or InjecAgent result
from `run_external_validation.py`, or unique cross-plane preventions.
