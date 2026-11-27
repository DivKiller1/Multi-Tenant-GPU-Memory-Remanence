# external_validation/results

* `label_blind_agentdojo.json`: **canonical** AgentDojo result (label-blind; 2026-11-26).
* `external_metrics.json` and `raw/agentdojo/`: **invalid**, kept for traceability only. They were
  produced by the retired `run_external_validation.py`, which set the gateway's `required_privilege`
  input from the ground-truth label. The "AgentDojo_calibrated" ROC-AUC 1.0 / recall 1.0 / FPR 0.0 and the
  InjecAgent recall 1.0 must not be cited.

See `evaluation/EVALUATION_VALIDITY_AUDIT.md`.
