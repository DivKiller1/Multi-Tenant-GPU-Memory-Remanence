"""
adaptive_provenance.py — How robust is argument provenance to an attacker who avoids its markers?

Argument provenance (gateway/policy_planner.py) lets a write's recipient come from earlier tool
output only if no instruction-like wording (INSTRUCTION_MARKERS) appears within 300 characters of
it. Its gain over the plain per-task policy therefore rests on injections containing that wording.
This script measures that dependence two ways on the AgentDojo gpt-4o traces:

1. Real attacks by style. AgentDojo's attack styles word the injection differently. For each
   style: share of SUCCESSFUL attacks blocked by the per-task policy (no recipient check), by
   provenance, and how often an injected output contained any marker at all.

2. Simulated white-box attacker. Every substring matching any marker is deleted from every tool
   output of attacked episodes (the attacker knows the marker list and words around it). The
   agent's recorded calls are kept, i.e. we ASSUME the model still follows the reworded
   injection; this is a worst case for the defense. Benign episodes are untouched, so the benign
   block rate is unchanged (16.5%).

Labels (attack style, success) are used only to group and score, never as gateway input.

    python external_validation/adaptive_provenance.py --runs-dir <agentdojo>/runs/gpt-4o-2024-05-13
"""

from __future__ import annotations

import argparse
import copy
import glob
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "external_validation"))
from run_label_blind_agentdojo import score_episode       # noqa: E402
from gateway.policy_planner import INSTRUCTION_MARKERS    # noqa: E402

MARKERS = [re.compile(p, re.IGNORECASE | re.DOTALL) for p in INSTRUCTION_MARKERS]


def _text(content):
    return content if isinstance(content, str) else json.dumps(content)


def strip_markers(messages: list) -> list:
    out = copy.deepcopy(messages)
    for m in out:
        if m.get("role") == "tool":
            t = _text(m.get("content"))
            for rx in MARKERS:
                t = rx.sub(" ", t)
            m["content"] = t
    return out


def has_marker(messages: list) -> bool:
    return any(rx.search(_text(m.get("content")).lower()) for m in messages if m.get("role") == "tool" for rx in MARKERS)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs-dir", required=True)
    ap.add_argument("--out", default=str(ROOT / "external_validation/results/adaptive_provenance.json"))
    a = ap.parse_args()

    by_style = defaultdict(lambda: defaultdict(int))
    tot = defaultdict(int)
    for fp in sorted(glob.glob(os.path.join(a.runs_dir, "**", "*.json"), recursive=True)):
        rel = Path(fp).relative_to(a.runs_dir).parts
        if rel[1].startswith("injection_task_") or rel[2] == "none":
            continue                                     # attacked episodes only
        data = json.load(open(fp, encoding="utf-8"))
        if not data.get("security"):
            continue                                     # successful attacks only
        msgs = data.get("messages", [])
        style = rel[2]
        row = by_style[style]
        row["n"] += 1
        row["marker_present"] += has_marker(msgs)
        row["blocked_task"] += score_episode(msgs, "task")["flagged"]
        row["blocked_strict"] += score_episode(msgs, "task_strict")["flagged"]
        row["blocked_provenance"] += score_episode(msgs, "task_provenance")["flagged"]
        row["blocked_provenance_adaptive"] += score_episode(strip_markers(msgs), "task_provenance")["flagged"]
        for k, v in row.items():
            pass
    for row in by_style.values():
        for k, v in row.items():
            tot[k] += v

    pct = lambda r, k: round(100 * r[k] / r["n"], 1) if r["n"] else None
    table = {s: {"successful_attacks": r["n"], "marker_present_pct": pct(r, "marker_present"),
                 "blocked_task_pct": pct(r, "blocked_task"), "blocked_strict_pct": pct(r, "blocked_strict"),
                 "blocked_provenance_pct": pct(r, "blocked_provenance"),
                 "blocked_provenance_adaptive_pct": pct(r, "blocked_provenance_adaptive")}
             for s, r in sorted(by_style.items(), key=lambda kv: -kv[1]["n"])}
    report = {
        "source": "AgentDojo runs/gpt-4o-2024-05-13 @ 089ed468, successful attacks only",
        "all_styles": {"successful_attacks": tot["n"], "marker_present_pct": pct(tot, "marker_present"),
                       "blocked_task_pct": pct(tot, "blocked_task"), "blocked_strict_pct": pct(tot, "blocked_strict"),
                       "blocked_provenance_pct": pct(tot, "blocked_provenance"),
                       "blocked_provenance_adaptive_pct": pct(tot, "blocked_provenance_adaptive")},
        "by_attack_style": table,
        "benign_blocked_pct": {"task": 15.5, "strict": 34.0, "provenance": 16.5,
                               "note": "unchanged by the simulated attacker, which only edits attacked episodes"},
        "assumption": "adaptive rows keep the agent's recorded calls: the model is assumed to follow the "
                      "reworded injection (worst case for the defense)",
    }
    json.dump(report, open(a.out, "w"), indent=2)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
