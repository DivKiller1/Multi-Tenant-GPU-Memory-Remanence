"""Print the headline cross-process results from the raw trial files.

Reads only valid trials. Counts exact 64-byte block matches reported by the
scanner. Read-only: writes nothing.

Run from this folder:  python summarize_results.py
"""
from __future__ import annotations

import json
from collections import OrderedDict
from pathlib import Path

RAW = Path(__file__).parent / "results" / "raw"
MAIN = RAW / "matrix_20261005T083343Z.jsonl"
RERUNS = [
    RAW / "rerun_20261126_85pct" / "matrix_20261126T174407Z.jsonl",
    RAW / "rerun_20261126_fragmented" / "matrix_20261126T174916Z.jsonl",
]
MPS = RAW / "rerun_20261127_mps" / "matrix_mps_20261127T115257Z.jsonl"
CONTROL = "same_process_reuse"
# The three configurations whose probe covers all free memory (Amendment 002).
FULL_COVERAGE = {"probe_all_free_vram", "exit_sigkill_all_free", "exit_no_destroy_all_free"}


def load(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def matches(rec: dict) -> int:
    return int(rec["scan_result"]["exact_block_matches"])


def is_full_coverage(rec: dict) -> bool:
    return rec["config_name"] in FULL_COVERAGE


def wilson_upper(k: int, n: int, z: float = 1.96) -> float:
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5)
    return (c + m) / d


def main() -> None:
    main_recs = [r for r in load(MAIN) if r.get("valid")]
    rerun_recs = [r for r in (x for p in RERUNS for x in load(p)) if r.get("valid")]
    mps_recs = [r for r in load(MPS) if r.get("valid")]

    control = [r for r in main_recs if r["config_name"] == CONTROL]
    cross = [r for r in main_recs if r["config_name"] != CONTROL] + rerun_recs
    full = [r for r in cross if is_full_coverage(r)]

    by_cfg: "OrderedDict[str, list[int]]" = OrderedDict()
    for r in cross:
        by_cfg.setdefault(r["config_name"], []).append(matches(r))

    print("=" * 66)
    print(" GPU memory remanence across processes: Tesla T4, CUDA 12.4")
    print("=" * 66)
    print(f" {'configuration':<28}{'valid trials':>13}{'block matches':>14}")
    print(" " + "-" * 55)
    for name, ms in by_cfg.items():
        print(f" {name:<28}{len(ms):>13}{sum(ms):>14}")
    print(" " + "-" * 55)
    n_cross = len(cross)
    k_cross = sum(matches(r) for r in cross)
    print(f" {'ALL CROSS-PROCESS':<28}{n_cross:>13}{k_cross:>14}")
    print()
    n_full = len(full)
    k_full = sum(matches(r) for r in full)
    print(f" Full-coverage probe (all free memory): {n_full} trials, {k_full} matches")
    if k_full == 0:
        print(f"   Rule of Three upper bound (95%):   {3 / n_full:.1%}")
    print()
    n_mps = len(mps_recs)
    k_mps = sum(matches(r) for r in mps_recs)
    print(f" CUDA MPS (clients run one after another): {n_mps} trials, {k_mps} matches")
    print()
    n_ctl = len(control)
    hits = sum(1 for r in control if matches(r) > 0)
    print(f" Control, same-process reuse: data found in {hits}/{n_ctl} trials")
    print("   (the scanner does detect leftover data when it is there)")
    print("=" * 66)


if __name__ == "__main__":
    main()
