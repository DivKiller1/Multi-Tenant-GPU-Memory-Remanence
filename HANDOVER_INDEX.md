# CONTEXT SWITCH MASTER INVENTORY & TRANSITION CHECKLIST

> **Document:** `HANDOVER_INDEX.md`  
> **Purpose:** Master entry point for any incoming AI coding agent or human engineer resuming this project.

---

## 1. Quick Orientation

If you have just arrived in this workspace via a context switch, here is what you need to know in 60 seconds:

1. **The Core Topic:** Multi-tenant GPU security in AI systems.
2. **The Key Finding:** 
   * **Cross-Process:** NVIDIA driver and hardware MMU enforce zeroing on modern GPUs. In 480 valid cross-process trials on a Tesla T4 (420 October, 60 November rerun), **0 bytes leaked** (pooled guaranteed-overlap upper bound $\le 3.3\%$).
   * **In-Process:** PyTorch's caching allocator retains **100% of freed tenant memory ($LR = 1.000$)** across requests in shared processes.
3. **The Strategy (Option C):** We reframed the project from a "Kubernetes Pod Scrubber" into an **Empirical GPU Isolation Boundary Study** coupled with an **Agent-Plane Tool-Call Security Gateway**.
4. **Status (updated 2026-11-27):** The two timed-out configs were rerun on a T4 (30/30 valid each, 0 matches; Amendment 003 §4). Task 4B **was run** on the laptop: in-process leak to co-resident code in 30/30 trials, fixed by `TenantIsolation` (0/30, ~1.4 ms per request); see `experiments/inprocess_isolation/PREREGISTRATION_4B.md`. CUDA MPS was rerun and completed on 2026-11-27 (90/90 valid, 0 matches; Amendment 004). Next: paper draft (`paper/draft.md`) and demo dry run.
5. **Gateway audit (2026-11-26):** the internal ROC-AUC 0.8741, AgentDojo ROC-AUC 1.0 / 100% recall, and "58 unique preventions" were produced by label leakage and are withdrawn. The canonical gateway result is the label-blind AgentDojo run (ROC-AUC 0.515 / 0.676). See `evaluation/EVALUATION_VALIDITY_AUDIT.md`.

---

## 2. Handover Document Map

We have generated 4 detailed briefing documents in the repository root:

| Document | Primary Contents & Focus |
|---|---|
| **[`HANDOVER_PROJECT_BRIEF.md`](file:///d:/Multi-Tenant-GPU-Memory-Remanence/HANDOVER_PROJECT_BRIEF.md)** | Executive summary, repository directory structure, current state of all tasks, and hardware resolutions. |
| **[`HANDOVER_ARCHITECTURAL_DECISIONS.md`](file:///d:/Multi-Tenant-GPU-Memory-Remanence/HANDOVER_ARCHITECTURAL_DECISIONS.md)** | Full strategic explanation of why Option C was adopted over Options A and B, mathematical proof of geometric overlap limits, and the Part B branch strategy. |
| **[`HANDOVER_EXPERIMENT_REFERENCE.md`](file:///d:/Multi-Tenant-GPU-Memory-Remanence/HANDOVER_EXPERIMENT_REFERENCE.md)** | Complete trial-by-trial results table (Task 3 matrix & Task 4A allocator), traceability mapping from claims to raw JSON/JSONL files. |
| **[`HANDOVER_TECHNICAL_GUIDE.md`](file:///d:/Multi-Tenant-GPU-Memory-Remanence/HANDOVER_TECHNICAL_GUIDE.md)** | Exact code fixes for CPU bottlenecks, specifications for the Part B HuggingFace/vLLM test, evaluation circularity resolution, and runbook. |

---

## 3. Project Documentation Alignment Checklist

Aligned with Option C on 2026-11-26 (also corrected: formal-run driver is 595.91.07, not 580.178.04, which was the pilot's; MPS n = 5, not 8; gateway metrics per the audit):

- [x] **`Project docs/01_Project_Master_Overview.md`**: isolation-boundary thesis, new abstract, outcomes table.
- [x] **`Project docs/02_Technical_Architecture_and_Methodology.md`**: process vs in-process boundary design; admission-gate prototype marked as not a contribution.
- [x] **`Project docs/03_Research_Prior_Art_and_Novelty.md`**: contribution claims rewritten; NVIDIAScape reframed as context only.
- [x] **`Project docs/04_Roadmap_Timeline_and_Milestones.md`**: actual timeline, criteria status, remaining milestones.
- [x] **`Project docs/05_Team_Roles_and_Responsibilities.md`**: deliverables record.
- [x] **`Project docs/06_Infrastructure_and_Setup_Guide.md`**: formal run vs pilot separated; RTX 2050 / "RTX 3050" label flagged as unverified.
- [x] **`Project docs/07_FAQ_Defense_Prep_and_Glossary.md`**: FAQ rewritten around the boundary and the audit.
- [x] **`README.md` & `THREAT_MODEL.md`**: trust boundaries B1–B5, summary, key numbers.
- [x] **Superseded CPSI-era files** (old paper, results section, research audits, progress tracker, architecture, run screenshots) moved to `archive/` with a README (2026-11-27). SRS re-specified 2026-11-27 (`srs_document/`; compile in Overleaf to confirm).

## 3a. Session Log — 2026-11-26

| Change | Files |
|---|---|
| Pattern generator vectorised (byte-identical, ~25× faster), chunked GPU writes, O(N²) fragment bug fixed; equivalence test added | `remlib/pattern.py`, `remlib/allocator.py`, `victim.py`, `test_pattern_fastpath.py`, `PREREGISTRATION_AMENDMENT_003.md` |
| MPS withdrawn (n = 5); Task 4B descoped | Amendment 003, `REPORT.md`, `COMPREHENSIVE_EXPERIMENT_RESULTS.md` |
| Gateway evaluation audit; label-blind AgentDojo evaluation; old runner retired | `evaluation/EVALUATION_VALIDITY_AUDIT.md`, `external_validation/run_label_blind_agentdojo.py`, `external_validation/results/label_blind_agentdojo.json`, `evaluation/dataset_generator.py` (header) |
| Docs aligned to Option C | see checklist above |

Note: the handover suggestion in `HANDOVER_TECHNICAL_GUIDE.md` §1 to tile a single 64 MiB seed was **not** used. It would repeat position counters and change the pre-registered pattern.

---

## 4. Hardware Reference Quick Card

* **Local Machine:** Laptop GPU = **NVIDIA GeForce RTX 2050** (4 GB VRAM, Driver `555.97`, Windows WDDM).
* **Cloud Instance:** AWS EC2 `g4dn.xlarge` = **NVIDIA Tesla T4** (16 GB VRAM, Driver `595.91.07`, Linux 6.8 AWS kernel).
* **AWS Status:** Instance `i-057235ae7ce0db8a2` was **TERMINATED**. 0 active instances running in `ap-south-1`.
