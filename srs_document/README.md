# Software Requirements Specification (SRS) — LaTeX Package

This directory contains the publication-grade Software Requirements Specification (SRS) for the university B.Tech Computer Science & Engineering Major Project:

**"GPU Tenant Isolation for Multi-Tenant AI Inference: An Isolation-Boundary Study, a Tenant-Isolation Layer, and an Agent Tool-Call Gateway"**

> Revised 2026-11-27: re-specified around the isolation-boundary study and the TenantIsolation layer. The earlier Kubernetes admission-gate / CPSI specification is withdrawn (see the revision history and Appendix C in the document).

- **Repository:** [https://github.com/DivKiller1/Multi-Tenant-GPU-Memory-Remanence](https://github.com/DivKiller1/Multi-Tenant-GPU-Memory-Remanence)
- **Project Team:** Pranav R Nair, Divyanshu Gaur, Sarthak Kamboj, Raghav Sharma
- **Faculty Mentor:** Dr. Bhavana Kaushik

---

## Directory Structure

```text
srs_document/
├── main.tex                 # Master LaTeX document (modular; imports diagrams/) -- edit this
├── main_monolithic.tex      # GENERATED single-file version (all 8 diagrams inlined) -- do not edit
├── build_monolithic.py      # Regenerates main_monolithic.tex and runs static checks
├── README.md                # This compilation and usage guide
└── diagrams/                # Standalone compilable/includable TikZ diagram source files
    ├── 01_use_case_diagram.tex       # Figure 1: Use Case Diagram
    ├── 02_class_diagram.tex          # Figure 2: Class Diagram (remlib, isolation, server, gateway)
    ├── 03_activity_diagram.tex       # Figure 3: Activity Diagram (request with scrub; gateway check)
    ├── 04_sequence_diagram.tex       # Figure 4: Sequence Diagrams (4A tenant switch, 4B audit trial)
    ├── 05_data_flow_diagram.tex      # Figure 5: Data Flow Diagrams (Level 0 & Level 1)
    ├── 06_state_diagram.tex          # Figure 6: GPU Memory Block State Diagram
    ├── 07_collaboration_diagram.tex  # Figure 7: Collaboration / Communication Diagram
    └── 08_deployment_diagram.tex     # Figure 8: Deployment Diagram (laptop, AWS T4, browser)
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
| **Honesty** | Strict empirical truthfulness | Every number traces to a result file; withdrawn results listed in Appendix C |

---

## Regenerating the single-file version

```bash
python srs_document/build_monolithic.py
```

Edit only `main.tex` and `diagrams/`. The script inlines the diagrams into `main_monolithic.tex` and checks braces, `\begin`/`\end` pairs, references and labels. It does not replace a real compile: build the PDF in Overleaf or with `latexmk` before submitting.

## Tracing to Codebase Modules

- **Cross-process audit:** `experiments/t4-remanence/` (`remlib/`, `victim.py`, `probe.py`, `run_matrix.py`, `validate_scanner.py`)
- **In-process audit:** `experiments/inprocess_isolation/two_tenant_leak.py`, `plugin_leak.py`
- **TenantIsolation layer:** `experiments/inprocess_isolation/tenant_isolation.py`
- **Server, benchmarks, demo:** `server.py`, `locustfile.py`, `bench_scrub.py`, `demo.py` (same folder)
- **Gateway (early stage):** `gateway/tool_gateway.py`, `gateway/perai.py`, `gateway/rvs.py`; evaluation in `external_validation/run_label_blind_agentdojo.py`
- **Dashboard:** `dashboard/`
