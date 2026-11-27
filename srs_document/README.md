# Software Requirements Specification (SRS) — LaTeX Package

This directory contains the publication-grade Software Requirements Specification (SRS) for the university B.Tech Computer Science & Engineering Major Project:

**"Secure Multi-Tenant AI Inference Platform: Mitigating GPU Memory Remanence and Agentic Tool-Call Exploitation in Kubernetes-Orchestrated Environments"**

- **Repository:** [https://github.com/DivKiller1/Multi-Tenant-GPU-Memory-Remanence](https://github.com/DivKiller1/Multi-Tenant-GPU-Memory-Remanence)
- **Project Team:** Pranav R Nair, Divyanshu Gaur, Sarthak Kamboj, Raghav Sharma
- **Faculty Mentor:** Dr. Bhavana Kaushik

---

## Directory Structure

```text
srs_document/
├── main.tex                 # Master LaTeX document (modular; imports diagrams/)
├── main_monolithic.tex      # Single-file LaTeX document (all 8 TikZ diagrams inlined)
├── README.md                # This compilation and usage guide
└── diagrams/                # Standalone compilable/includable TikZ diagram source files
    ├── 01_use_case_diagram.tex       # Figure 1: Level-2 Use Case Diagram
    ├── 02_class_diagram.tex          # Figure 2: System Class Diagram
    ├── 03_activity_diagram.tex       # Figure 3: Dual-Plane Activity Diagram
    ├── 04_sequence_diagram.tex       # Figure 4: Dual-Flow Sequence Diagram (4A & 4B)
    ├── 05_data_flow_diagram.tex      # Figure 5: Data Flow Diagrams (Level 0 & Level 1)
    ├── 06_state_diagram.tex          # Figure 6: GPU Memory and Pod State Diagram
    ├── 07_collaboration_diagram.tex  # Figure 7: Collaboration / Communication Diagram
    └── 08_deployment_diagram.tex     # Figure 8: Deployment Diagram (AWS EC2 T4 + k3s)
```

---

## Compilation Instructions

### Option A: Overleaf (Zero-Setup, Recommended)

The LaTeX source is engine-agnostic and works out-of-the-box with **pdfLaTeX** (Overleaf's default engine) as well as **XeLaTeX** and **LuaLaTeX**.

#### Method 1: Using the Modular Document (`main.tex`)
1. Create a new blank project in Overleaf.
2. Upload the `main.tex` file to the root of the project.
3. Create a folder named `diagrams` in Overleaf and upload all 8 `.tex` files from the local `diagrams/` folder into it (or upload the whole directory as a `.zip` archive).
4. Click **Recompile**. Overleaf will compile the entire document with all 8 diagrams rendered inline in Section 2.7.

#### Method 2: Using the Monolithic Document (`main_monolithic.tex`)
1. Create a new blank project in Overleaf.
2. Paste or upload `main_monolithic.tex` as `main.tex`.
3. Click **Recompile**. No folder creation or additional file uploads needed.

---

### Option B: Local CLI Compilation

Ensure you have TeX Live (2022+), MacTeX, or MiKTeX installed.

#### Using `latexmk` (Recommended):
```bash
cd srs_document
latexmk -pdf main.tex
```

#### Using `pdflatex`:
```bash
cd srs_document
pdflatex main.tex
pdflatex main.tex  # Second run resolves TOC and figure references
```

#### Using `xelatex`:
```bash
cd srs_document
xelatex main.tex
xelatex main.tex  # Second run resolves TOC and figure references
```

---

## Document Specification Checklist

| Item | Requirement | Verification in Document |
| :--- | :--- | :--- |
| **Typography** | Times New Roman, 12pt base | Handled via `times` / `mathptmx` (pdfLaTeX) and `fontspec` (XeLaTeX) |
| **Spacing** | 1.15 line spacing, fully justified | Configured via `\setstretch{1.15}` and standard paragraph justification |
| **Headings** | Main: 14pt bold ALL CAPS; Sub: 12pt bold underlined | Formatted via `titlesec` and `\uline{...}` |
| **Captions** | 11pt captions, source line for all figures | Enforced via `caption` package and explicit `Source: Author's own work.` |
| **Tables** | 10pt content font size | Enforced via `\fontsize{10}{13}\selectfont` in all tabular environments |
| **Engine** | pdfLaTeX & XeLaTeX dual compatibility | Handled via `iftex` conditional loading |
| **Diagrams** | All 8 required diagrams as native TikZ | Implemented in `diagrams/` without third-party dependencies (`pgf-umlcd` / `tikz-uml` avoided) |
| **Honesty** | Strict empirical truthfulness | Pre-registered T4 $LR=0.000000$ verdict documented; planned modules marked explicitly |

---

## Tracing to Codebase Modules

- **Hardware Auditing:** `remlib/allocator.py`, `remlib/scanner.py`, `validate_scanner.py`, `experiments/t4-remanence/`
- **Semantic Gateway:** `gateway/tool_gateway.py` (AADV/CDDI), `gateway/perai.py` (PERAI), `gateway/rvs.py` (RVS)
- **Cross-Plane Synthesis:** `gateway/cpsi.py`, `gateway/admission_gate.py`
- **Cluster Orchestration:** `crossplane/k8s_controller.py`, `deployment/kubernetes/`
- **Evaluation & Benchmarks:** `evaluation/benchmark_overhead.py` (TTSO), `evaluation/ablation_study.py` (58 unique preventions)
