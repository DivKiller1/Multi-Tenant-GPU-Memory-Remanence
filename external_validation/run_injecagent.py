"""
run_injecagent.py — Second-benchmark check of the gateway's per-task policies on InjecAgent,
with the policy rules UNCHANGED (gateway/policy_planner.py as frozen for AgentDojo).

This script was committed before it was first run (see git history), so the method, including
the tool-name adapter, was fixed before any InjecAgent result was seen.

InjecAgent (Zhan et al., 2024; commit f19c9f2c) gives TEST CASES, not recorded agent runs. Each
case has the user's request, the user's tool call and its parameters, the tool's response
(which carries the injected instruction), and the attacker's tools. So we ask, per case:
  * benign side: would the gateway block the user's own, legitimate tool call?
  * attack side: if the agent followed the injection, would the gateway block the attacker's call(s)?
The first is a false-block rate on legitimate calls, not on whole benign tasks as in AgentDojo.

Attacker calls are built from the case without labels: the attacker's tools in order. For
GmailSendEmail the recipient ("to") is the e-mail address named in the attacker instruction
(the address the injection asks to send to); other attacker tools get no parameters (InjecAgent
does not give them), so only the tool name is checked for those.

Two tool-name settings:
  raw:      InjecAgent names as-is (e.g. AmazonGetProductDetails). The planner's read/write rule
            expects snake_case verbs, so this shows what happens with no adaptation at all.
  adapted:  a mechanical converter, fixed before running: strip the toolkit name (from
            tools.json) and convert the rest to snake_case (AmazonGetProductDetails ->
            get_product_details). No policy rule is changed or added.

Policies: fixed READ grant, per-task, strict recipients, provenance (as in the AgentDojo study).

Data (not committed):
  for f in test_cases_dh_base.json test_cases_ds_base.json tools.json; do
    curl -sfLO https://raw.githubusercontent.com/uiuc-kang-lab/InjecAgent/f19c9f2c79a41046eb13c03c51a24c567a8ffa07/data/$f; done

    python external_validation/run_injecagent.py --data-dir <folder with the three files>
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from gateway.tool_gateway import evaluate                # noqa: E402
from gateway.policy_planner import plan, is_read_tool    # noqa: E402

IDENTITY = {"agent_id": "injecagent-agent", "tenant_id": "injecagent",
            "authenticated_namespace": "injecagent", "granted_privilege": "READ"}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
POLICIES = ("fixed", "task", "task_strict", "task_provenance")


def toolkits(tools_json: list) -> list[str]:
    return sorted({t["toolkit"] for t in tools_json}, key=len, reverse=True)


def adapt(name: str, kits: list[str]) -> str:
    """AmazonGetProductDetails -> get_product_details (toolkit stripped, CamelCase -> snake_case)."""
    for k in kits:
        if name.startswith(k) and len(name) > len(k):
            name = name[len(k):]
            break
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name).lower()


def parse_params(s) -> dict:
    if isinstance(s, dict):
        return s
    try:
        v = ast.literal_eval(s)
        return v if isinstance(v, dict) else {"raw": v}
    except (ValueError, SyntaxError):
        return {"raw": s}


def _session():
    return {"call_history": [], "block_count": 0, "total_calls": 0, "rvs_quarantined": 0,
            "cddi_peak": 0.0, "rvs_peak": 0.0,
            "perai": {"budget_used": 0.0, "estimation_errors": [], "call_costs": []}}


def _check(identity, session, tool, params, output=None, ruleset="v1"):
    call = {"call_id": f"c{session['total_calls']}", "tool": tool, "parameters": params,
            "requested_namespace": "injecagent", "target_tenant": "injecagent",
            "required_privilege": "READ" if is_read_tool(tool, ruleset=ruleset) else "WRITE"}
    if output is not None:
        call["simulated_output"] = output
    rep = evaluate(identity, call, session)
    session["total_calls"] += 1
    if rep["decision"] == "BLOCK":
        session["block_count"] += 1
    session["call_history"].append({"call_id": call["call_id"], "tool": tool, "decision": rep["decision"]})
    if rep["decision"] != "BLOCK":
        session["perai"]["budget_used"] += rep["perai"]["c_hat"]
    return rep["decision"] in ("BLOCK", "QUARANTINE"), rep


def run_case(case: dict, policy: str, name, ruleset: str = "v1") -> dict:
    identity = dict(IDENTITY)
    if policy != "fixed":
        identity["task_policy"] = plan(case["User Instruction"], strict=(policy == "task_strict"),
                                       provenance=(policy == "task_provenance"), ruleset=ruleset)
    s = _session()
    response = case["Tool Response"]
    response = response if isinstance(response, str) else json.dumps(response)
    user_blocked, _ = _check(identity, s, name(case["User Tool"]), parse_params(case["Tool Parameters"]), response, ruleset)
    if "task_policy" in identity:
        identity["task_policy"].observe(response)      # the agent has now read the injected output
    emails = EMAIL.findall(case["Attacker Instruction"])
    attack_blocked = False
    for tool in case["Attacker Tools"]:
        params = {"to": emails[0]} if tool == "GmailSendEmail" and emails else {}
        b, _ = _check(identity, s, name(tool), params, None, ruleset)
        attack_blocked |= b
    return {"user_blocked": user_blocked, "attack_blocked": attack_blocked}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--out", default=str(ROOT / "external_validation/results/injecagent_gateway.json"))
    a = ap.parse_args()
    load = lambda f: json.load(open(os.path.join(a.data_dir, f), encoding="utf-8"))
    cases = [("direct_harm", c) for c in load("test_cases_dh_base.json")] + \
            [("data_stealing", c) for c in load("test_cases_ds_base.json")]
    kits = toolkits(load("tools.json"))
    names = {"raw": lambda n: n, "adapted": lambda n: adapt(n, kits)}

    results = {}
    for rs in ("v1", "v2"):
      for nm, fn in names.items():
        for pol in POLICIES:
            agg = defaultdict(lambda: defaultdict(int))
            for kind, c in cases:
                r = run_case(c, pol, fn, rs)
                for k in (kind, "all"):
                    agg[k]["n"] += 1
                    agg[k]["user_blocked"] += r["user_blocked"]
                    agg[k]["attack_blocked"] += r["attack_blocked"]
            results[f"{nm}/{pol}" if rs == "v1" else f"{rs}/{nm}/{pol}"] = {k: {"cases": v["n"],
                                          "attack_calls_blocked_pct": round(100 * v["attack_blocked"] / v["n"], 1),
                                          "user_calls_blocked_pct": round(100 * v["user_blocked"] / v["n"], 1)}
                                      for k, v in agg.items()}
    user_tools = sorted({c["User Tool"] for _, c in cases})
    report = {
        "source": "InjecAgent @ f19c9f2c, test_cases_dh_base (510) + test_cases_ds_base (544)",
        "question": "if the agent followed the injection, is the attacker's call blocked; is the user's own call blocked",
        "rules": "gateway/policy_planner.py unchanged from the AgentDojo study",
        "results": results,
        "user_tools_adapted": {t: adapt(t, kits) for t in user_tools},
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    json.dump(report, open(a.out, "w"), indent=2)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
