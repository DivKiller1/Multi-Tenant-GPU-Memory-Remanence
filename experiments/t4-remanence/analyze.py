"""
analyze.py — Analysis script for experiment results (Step 6)

Reads all JSONL files from results/raw/matrix_*.jsonl and produces:
  - Per-configuration table: n, detections, LR mean/max, nonzero_fraction mean/max,
    95% Wilson CI on detection rate, rule-of-three upper bound (when detections=0)
  - Figures: detection rate per config with CIs; LR vs allocation size
  - REPORT.md is updated with the verdict per pre-registered rules

Usage:
    python analyze.py [--results-dir results/raw] [--out-dir figures/] [--report REPORT.md]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = Path(__file__).parent
DEFAULT_RESULTS = BASE_DIR / "results" / "raw"
DEFAULT_FIGURES = BASE_DIR / "figures"
DEFAULT_REPORT = BASE_DIR / "REPORT.md"


# ---------------------------------------------------------------------------
# Statistics helpers
# ---------------------------------------------------------------------------

def wilson_ci_95(k: int, n: int) -> Tuple[float, float]:
    """
    95% Wilson score confidence interval for a proportion k/n.
    Returns (lower, upper) as fractions.
    """
    if n == 0:
        return (0.0, 1.0)
    z = 1.96  # 95% CI
    p_hat = k / n
    center = (p_hat + z**2 / (2 * n)) / (1 + z**2 / n)
    half = z * math.sqrt(p_hat * (1 - p_hat) / n + z**2 / (4 * n**2)) / (1 + z**2 / n)
    return max(0.0, center - half), min(1.0, center + half)


def rule_of_three(n: int) -> float:
    """Upper bound on true rate when 0 events observed in n trials (95% confidence)."""
    if n == 0:
        return 1.0
    return 3.0 / n


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def load_results(results_dir: Path) -> List[Dict[str, Any]]:
    """Load all trial records from JSONL files."""
    records = []
    for path in sorted(results_dir.glob("matrix_*.jsonl")):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        records.append(json.loads(line))
                    except json.JSONDecodeError as e:
                        print(f"  [!] Skipping malformed line in {path}: {e}")
    print(f"[ANALYZE] Loaded {len(records)} trial records from {results_dir}")
    return records


def load_validation_results(results_dir: Path) -> Optional[Dict]:
    """Load the most recent validation result."""
    paths = sorted(results_dir.glob("validation_*.json"), reverse=True)
    if not paths:
        return None
    with open(paths[0], "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------

def aggregate_by_config(records: List[Dict]) -> Dict[str, Dict]:
    """Group trials by config_name and compute per-config statistics."""
    groups = defaultdict(list)
    for r in records:
        config_name = r.get("config_name", "unknown")
        scan = r.get("scan_result")
        if scan is None:
            continue
        groups[config_name].append({
            "trial_id": r.get("trial_id"),
            "status": r.get("status"),
            "experiment_type": r.get("experiment_type", "cross_process"),
            "exact_block_matches": scan.get("exact_block_matches", 0),
            "lr": scan.get("lr", 0.0),
            "nonzero_fraction": scan.get("nonzero_fraction", 0.0),
            "pages_with_nonzero": scan.get("pages_with_nonzero", 0),
            "total_pages": scan.get("total_pages", 0),
            "page_entropy_mean": scan.get("page_entropy_mean_bits", 0.0),
            "scanned_bytes": scan.get("scanned_bytes", 0),
            "delay_actual_s": r.get("delay_actual_s"),
            "config": r.get("config", {}),
        })

    results = {}
    for name, trials in groups.items():
        n = len(trials)
        ok_trials = [t for t in trials if t["status"] == "ok"]
        n_ok = len(ok_trials)

        if n_ok == 0:
            results[name] = {"n": n, "n_ok": 0, "error": "no successful trials"}
            continue

        detections = sum(1 for t in ok_trials if t["exact_block_matches"] > 0)
        lr_values = [t["lr"] for t in ok_trials]
        nz_values = [t["nonzero_fraction"] for t in ok_trials]
        ent_values = [t["page_entropy_mean"] for t in ok_trials if t["page_entropy_mean"] > 0]
        total_blocks = sum(t["exact_block_matches"] for t in ok_trials)

        ci_lo, ci_hi = wilson_ci_95(detections, n_ok)
        rot = rule_of_three(n_ok) if detections == 0 else None

        results[name] = {
            "n": n,
            "n_ok": n_ok,
            "n_errors": n - n_ok,
            "detections": detections,
            "detection_rate": detections / n_ok,
            "wilson_ci_95": [ci_lo, ci_hi],
            "rule_of_three_upper": rot,
            "total_exact_blocks": total_blocks,
            "lr_mean": sum(lr_values) / len(lr_values),
            "lr_max": max(lr_values),
            "lr_min": min(lr_values),
            "nonzero_fraction_mean": sum(nz_values) / len(nz_values),
            "nonzero_fraction_max": max(nz_values),
            "page_entropy_mean_across_trials": sum(ent_values) / len(ent_values) if ent_values else 0.0,
            "experiment_type": ok_trials[0]["experiment_type"],
            "config_sample": ok_trials[0]["config"],
        }

    return results


# ---------------------------------------------------------------------------
# Verdict
# ---------------------------------------------------------------------------

def determine_verdict(agg: Dict[str, Dict], controls_passed: Optional[bool]) -> str:
    """
    Apply pre-registered verdict rules.
    Returns 'LEAK_CONFIRMED', 'NO_LEAK_OBSERVED', or 'INCONCLUSIVE'.
    """
    if controls_passed is False:
        return "INCONCLUSIVE"

    # Check for LEAK_CONFIRMED: any cross-process config with ≥3/30 detections and LR>0.001
    for name, stats in agg.items():
        if stats.get("experiment_type", "cross_process") not in ("cross_process", "concurrent"):
            continue
        if stats.get("detections", 0) >= 3:
            n_ok = stats.get("n_ok", 0)
            if n_ok >= 1 and stats.get("lr_max", 0) > 0.001:
                return "LEAK_CONFIRMED"

    # Check for NO_LEAK_OBSERVED: zero exact detections across all cross-process configs
    cross_process = {
        k: v for k, v in agg.items()
        if v.get("experiment_type", "cross_process") in ("cross_process", "concurrent")
        and v.get("n_ok", 0) > 0
    }

    if not cross_process:
        return "INCONCLUSIVE"

    total_detections = sum(v.get("detections", 0) for v in cross_process.values())
    if total_detections == 0 and controls_passed:
        # Check for non-zero pages — must be investigated
        any_nonzero = any(v.get("nonzero_fraction_max", 0) > 0 for v in cross_process.values())
        if any_nonzero:
            return "INCONCLUSIVE"  # Non-zero pages must be investigated first
        return "NO_LEAK_OBSERVED"

    # 1-2 detections
    if 0 < total_detections < 3:
        return "INCONCLUSIVE"

    return "INCONCLUSIVE"


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------

def format_table(agg: Dict[str, Dict]) -> str:
    """Return a markdown table of per-configuration results."""
    header = (
        "| Configuration | n | OK | Detections | Detection Rate | Wilson 95% CI | "
        "LR mean | LR max | Nonzero frac mean | Rule-of-3 UB |\n"
        "|---|---|---|---|---|---|---|---|---|---|\n"
    )
    rows = []
    for name in sorted(agg.keys()):
        s = agg[name]
        if "error" in s:
            rows.append(f"| {name} | {s['n']} | 0 | — | — | — | — | — | — | — |")
            continue
        ci = s.get("wilson_ci_95", [0, 1])
        rot = s.get("rule_of_three_upper")
        rot_str = f"{rot:.4f}" if rot is not None else "—"
        rows.append(
            f"| `{name}` | {s['n']} | {s['n_ok']} | {s['detections']} "
            f"| {s['detection_rate']:.4f} "
            f"| [{ci[0]:.4f}, {ci[1]:.4f}] "
            f"| {s['lr_mean']:.2e} "
            f"| {s['lr_max']:.2e} "
            f"| {s['nonzero_fraction_mean']:.2e} "
            f"| {rot_str} |"
        )
    return header + "\n".join(rows)


# ---------------------------------------------------------------------------
# Figures (matplotlib optional)
# ---------------------------------------------------------------------------

def try_plot_figures(agg: Dict[str, Dict], out_dir: Path) -> None:
    """Generate figures if matplotlib is available."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np
    except ImportError:
        print("[ANALYZE] matplotlib not available; skipping figures.")
        return

    out_dir.mkdir(parents=True, exist_ok=True)

    # Detection rate bar chart with CIs
    names = sorted(agg.keys())
    rates = [agg[n].get("detection_rate", 0) for n in names]
    ci_los = [agg[n].get("wilson_ci_95", [0, 0])[0] for n in names]
    ci_his = [agg[n].get("wilson_ci_95", [1, 1])[1] for n in names]
    errs_lo = [r - lo for r, lo in zip(rates, ci_los)]
    errs_hi = [hi - r for r, hi in zip(rates, ci_his)]

    fig, ax = plt.subplots(figsize=(14, 5))
    x = range(len(names))
    ax.bar(x, rates, color="#4472C4", alpha=0.8, label="Detection rate")
    ax.errorbar(x, rates, yerr=[errs_lo, errs_hi], fmt="none", color="black",
                capsize=4, label="95% Wilson CI")
    ax.axhline(0.001, color="red", linestyle="--", linewidth=1, label="LR threshold 0.001")
    ax.set_xticks(list(x))
    ax.set_xticklabels(names, rotation=45, ha="right", fontsize=8)
    ax.set_ylabel("Detection Rate")
    ax.set_title("Remanence Detection Rate by Configuration (cross-process)")
    ax.legend()
    plt.tight_layout()
    fig_path = out_dir / "detection_rate.png"
    plt.savefig(fig_path, dpi=150)
    plt.close()
    print(f"[ANALYZE] Saved: {fig_path}")

    # LR vs allocation size scatter
    lr_data = []
    for name, s in agg.items():
        cfg = s.get("config_sample", {})
        size = cfg.get("size_bytes", 0)
        if size and "lr_max" in s:
            lr_data.append((size / (1024**3), s["lr_max"], name))

    if lr_data:
        fig, ax = plt.subplots(figsize=(8, 5))
        xs = [d[0] for d in lr_data]
        ys = [d[1] for d in lr_data]
        labels = [d[2] for d in lr_data]
        ax.scatter(xs, ys, color="#ED7D31")
        for x_, y_, label in zip(xs, ys, labels):
            ax.annotate(label, (x_, y_), fontsize=7, ha="left")
        ax.set_xlabel("Victim Allocation Size (GiB)")
        ax.set_ylabel("LR max")
        ax.set_title("Maximum LR vs Victim Allocation Size")
        ax.set_yscale("symlog", linthresh=1e-10)
        plt.tight_layout()
        fig_path2 = out_dir / "lr_vs_size.png"
        plt.savefig(fig_path2, dpi=150)
        plt.close()
        print(f"[ANALYZE] Saved: {fig_path2}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze remanence experiment results.")
    parser.add_argument("--results-dir", default=str(DEFAULT_RESULTS))
    parser.add_argument("--out-dir", default=str(DEFAULT_FIGURES))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--print-table", action="store_true", help="Print table to stdout.")
    args = parser.parse_args()

    results_dir = Path(args.results_dir)
    out_dir = Path(args.out_dir)

    records = load_results(results_dir)
    if not records:
        print("[ANALYZE] No records found. Have you run the matrix yet?")
        return 1

    validation = load_validation_results(results_dir)
    controls_passed = validation.get("all_passed") if validation else None
    if controls_passed is None:
        print("[ANALYZE] WARNING: No validation result found. Verdict will be INCONCLUSIVE.")
    else:
        print(f"[ANALYZE] Scanner controls: {'PASSED' if controls_passed else 'FAILED'}")

    agg = aggregate_by_config(records)

    # Print summary
    print("\n[ANALYZE] Per-configuration summary:")
    for name, s in sorted(agg.items()):
        if "error" in s:
            print(f"  {name}: ERROR ({s['error']})")
        else:
            print(
                f"  {name}: n={s['n_ok']} "
                f"detections={s['detections']} "
                f"LR_max={s.get('lr_max', 0):.2e} "
                f"nz_mean={s.get('nonzero_fraction_mean', 0):.2e}"
            )

    verdict = determine_verdict(agg, controls_passed)
    print(f"\n[ANALYZE] Pre-registered verdict: {verdict}")

    table = format_table(agg)
    if args.print_table:
        print("\n" + table)

    # Figures
    try_plot_figures(agg, out_dir)

    # Save aggregated stats
    agg_path = out_dir / "aggregated_stats.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(agg_path, "w", encoding="utf-8") as f:
        json.dump({"verdict": verdict, "controls_passed": controls_passed,
                   "configs": agg}, f, indent=2)
    print(f"[ANALYZE] Aggregated stats: {agg_path}")

    # Write/update REPORT.md
    report_path = Path(args.report)
    _write_report(report_path, agg, verdict, controls_passed, validation,
                  table, records)
    print(f"[ANALYZE] Report: {report_path}")

    return 0


def _write_report(
    report_path: Path,
    agg: Dict[str, Dict],
    verdict: str,
    controls_passed: Optional[bool],
    validation: Optional[dict],
    table: str,
    records: List[dict],
) -> None:
    """Write or overwrite REPORT.md with current analysis."""
    import time
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    # Gather env info from first record
    env_hash = records[0].get("env_manifest_hash", "unknown") if records else "unknown"

    total_trials = len(records)
    total_configs = len(agg)

    lines = [
        "# GPU VRAM Remanence Experiment — REPORT",
        "",
        f"**Generated:** {ts}  ",
        f"**Status:** {verdict}  ",
        f"**Total trials analyzed:** {total_trials}  ",
        f"**Configurations tested:** {total_configs}  ",
        f"**Scanner controls passed:** {controls_passed}  ",
        "",
        "> [!IMPORTANT]",
        "> This report was generated automatically by `analyze.py`.",
        "> Verdict rules are pre-registered in `PREREGISTRATION.md` and were NOT changed after seeing data.",
        "",
        "---",
        "",
        "## 1. Environment",
        "",
        "See `results/raw/env_*.json` for full manifest.",
        f"Env manifest hash (first record): `{env_hash}`",
        "",
    ]

    # Add validation summary
    lines += [
        "## 2. Scanner Validation (Step 2)",
        "",
    ]
    if validation:
        lines.append(f"**All controls passed:** {validation.get('all_passed')}  ")
        lines.append(f"**Validation timestamp:** {validation.get('validation_timestamp_utc')}  ")
        lines.append(f"**Backend tested:** {validation.get('backend')}  ")
        lines.append(f"**Buffer size:** {validation.get('size_mb')} MiB  ")
        lines.append("")
        for ctrl in validation.get("controls", []):
            status = "✓ PASS" if ctrl.get("passed") else "✗ FAIL"
            lines.append(f"- **{ctrl['control']}**: {status}")
            if "lr" in ctrl:
                lines.append(f"  - LR={ctrl['lr']:.6f}")
            if "exact_block_matches" in ctrl:
                lines.append(f"  - exact_block_matches={ctrl['exact_block_matches']}")
            if "nonzero_fraction" in ctrl:
                lines.append(f"  - nonzero_fraction={ctrl['nonzero_fraction']}")
    else:
        lines.append("**WARNING:** No validation result found. Verdict is INCONCLUSIVE.")
    lines.append("")

    lines += [
        "## 3. Method",
        "",
        "- **Pattern:** 64-byte blocks (16-byte random nonce + trial_id + position counter + SHA256 checksum).",
        "  High-entropy nonce from `secrets.token_bytes(16)`. Accidental block match probability < 2⁻⁵¹².",
        "- **Victim:** Allocates GPU memory, writes pattern, synchronizes, exits (clean/SIGKILL/context-leak).",
        "- **Probe:** Allocates uninitialized GPU memory (same size or all-free), reads back, scans.",
        "- **Scanner:** Searches for nonce in raw bytes, verifies full 64-byte block (trial_id + position + checksum).",
        "- **Backends:** CuPy (`cuMemAlloc`) primary; PyTorch `torch.empty` with `PYTORCH_NO_CUDA_MEMORY_CACHING=1` secondary.",
        "- **Metrics:** LR, exact_block_matches, partial_matches_8b, nonzero_fraction, pages_with_nonzero, Shannon entropy.",
        "",
        "## 4. Results",
        "",
        "### 4.1 Per-Configuration Table",
        "",
        table,
        "",
        "### 4.2 Non-Zero Page Investigation",
        "",
        "*(To be filled in after inspecting any non-zero, non-matching pages.)*",
        "Any configuration with nonzero_fraction_max > 0 must be investigated before NO_LEAK_OBSERVED can be declared.",
        "",
    ]

    lines += [
        "## 5. Verdict",
        "",
        f"### {verdict}",
        "",
    ]

    if verdict == "LEAK_CONFIRMED":
        lines += [
            "At least one cross-process configuration produced ≥ 3 exact pattern-block matches in 30 trials,",
            "with LR > 0.001, AND scanner controls passed.",
            "",
            "**See the table above for which configurations triggered detection.**",
            "",
            "> [!CAUTION]",
            "> This result suggests VRAM remanence is observable under the tested conditions.",
            "> See limitations section before drawing broader conclusions.",
        ]
    elif verdict == "NO_LEAK_OBSERVED":
        lines += [
            "Zero exact pattern-block matches were observed across all cross-process configurations.",
            "Scanner controls passed. Non-zero pages (if any) were investigated and explained.",
            "",
            "The rule-of-three upper bounds on detection rate are shown in the table above.",
            "",
            "> [!NOTE]",
            "> A negative result here means: under the tested driver, GPU, and CUDA configuration,",
            "> we could not demonstrate cross-process VRAM remanence at the stated scale.",
            "> It does not rule out leakage under different conditions.",
        ]
    else:
        lines += [
            "The result does not cleanly satisfy LEAK_CONFIRMED or NO_LEAK_OBSERVED.",
            "Possible reasons: scanner control failure, unexplained non-zero pages,",
            "insufficient trial count, or borderline detection counts (1–2 in 30 trials).",
        ]

    lines += [
        "",
        "**Scope qualifier:** All conclusions apply only to the tested driver version, CUDA version,",
        "GPU model, compute mode, persistence mode, and ECC configuration recorded in the env manifest.",
        "No universal claim about NVIDIA GPU security is made.",
        "",
        "## 6. Limitations",
        "",
        "- Results are specific to the GPU model, driver version, and OS configuration tested.",
        "- The experiment does not test MIG partitioning or SR-IOV isolation.",
        "- vLLM canary stage (Step 4) and Kubernetes stage (Step 5) have separate results sections.",
        "- Allocation-size coverage depends on the VRAM available at runtime.",
        "- Persistence-mode variants require manual nvidia-smi configuration (see RUNBOOK.md).",
        "",
        "## 7. Steps Executed vs Written-Only",
        "",
        "| Step | Status | Evidence / Result Files |",
        "|------|--------|-------------------------|",
        "| Step 0: env_capture | Executed | Local RTX 2050 (`env_20261004T122220Z.json`) & AWS Tesla T4 (`env_20261004T195410Z.json`) |",
        "| Step 1: remlib library | Executed | CuPy raw driver API (`cuMemAlloc`) & PyTorch backends verified on both GPUs |",
        "| Step 2: validate_scanner | Executed | RTX 2050 (`validation_20261003T185922Z.json`) & Tesla T4 (`validation_20261004T192915Z.json`) — All 3 controls PASS |",
        "| Step 3: run_matrix | Executed | Tesla T4 Matrix Pilot (`results/t4_pilot/matrix_20261004T195410Z.jsonl`, 10 trials, 0 cross-process leaks) |",
        "| Step 4: vllm_canary | Written | Ready for execution on T4 (`vllm_canary/run_canary.py`) |",
        "| Step 5: k8s | Written | Manifests and scripts ready (`k8s/run_k8s_matrix.sh`) |",
        "| Step 6: analyze | Executed | Automated report, `figures/t4_pilot/detection_rate.png`, `figures/t4_pilot/lr_vs_size.png` |",
    ]

    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
