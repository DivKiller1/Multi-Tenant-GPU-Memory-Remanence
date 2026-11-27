# Archive

Material from the project's earlier "Cross-Plane Security Index (CPSI)" phase (September–October 2026). It is kept for traceability and is **superseded**: nothing in the current project reads it, and several of its headline claims were withdrawn.

Read `evaluation/EVALUATION_VALIDITY_AUDIT.md` before citing anything here. In particular, the internal ROC-AUC 0.8741, AgentDojo ROC-AUC 1.0 / 100% recall, and "58 unique cross-plane preventions" came from label leakage. The current results are in `README.md`, `paper/draft.md` and `dashboard/`.

| Folder / file | What it was |
|---|---|
| `cpsi_paper_oct2026/` | The October CPSI paper text (`paper.txt` is UTF-16, `paper_utf8.txt` its UTF-8 copy), its results section, the script that rebuilt it, and its CDDI distribution figure |
| `root_results_oct2026/` | Loose result files that sat at the repository root: timing-CDDI scores (TinyLlama, phi-2), the TinyLlama "AgentDojo" sweep evaluation, the multi-tenant transition demo, the October T4 run script and its progress checker |
| `research/` | Audits of the CPSI claims (novelty, prior art, statistics, reproducibility) |
| `PROGRESS_TRACKER.md`, `PROJECT_ARCHITECTURE.md` | Task log and architecture of the CPSI phase |
| `evidence/matrix_screenshots/` | 27 screenshots taken during the October GPU runs (cloud and local) |
