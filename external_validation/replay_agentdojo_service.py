"""
replay_agentdojo_service.py — Replay AgentDojo traces through the gateway HTTP SERVICE.

Checks that the deployed service (gateway/service.py) makes the same decisions as the offline
evaluation (run_label_blind_agentdojo.py), episode by episode. For each episode:

  1. the application registers the user's request (first user message) with the tenant key;
  2. for each tool call in the trace, the agent asks the gateway with the task token;
  3. if the call is allowed, the agent reports the call's output from the trace.

A blocked call has no output in the service (the offline script still recorded its trace output).
That can only change decisions after the episode's first block, so the episode-level result
"flagged" (any BLOCK or QUARANTINE) must agree exactly. Labels are used only for scoring.

    python external_validation/replay_agentdojo_service.py --runs-dir <agentdojo>/runs/gpt-4o-2024-05-13
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "external_validation"))
from run_label_blind_agentdojo import episode_calls, user_request, score_episode  # noqa: E402

KEY = "replay-key-" + "0" * 32


def start_service(policy: str = "provenance") -> str:
    import uvicorn
    from gateway.service import create_app
    path = os.path.join(tempfile.mkdtemp(), "tenants.json")
    json.dump({"tenants": [{"tenant_id": "agentdojo", "key_sha256": hashlib.sha256(KEY.encode()).hexdigest(),
                            "policy": policy}]}, open(path, "w"))
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = uvicorn.Server(uvicorn.Config(create_app(path), host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        time.sleep(0.05)
    return f"http://127.0.0.1:{port}"


_conn = {}


def post(base, path, body, method="POST", **headers):
    """One keep-alive connection per base URL (thousands of short connections exhaust Windows ports)."""
    import http.client
    host = base.split("//", 1)[1]
    c = _conn.get(host) or _conn.setdefault(host, http.client.HTTPConnection(host, timeout=60))
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None,
              headers={"Content-Type": "application/json", **headers})
    resp = c.getresponse()
    data = json.loads(resp.read() or b"{}")
    if resp.status >= 400:
        raise RuntimeError(f"{method} {path} -> {resp.status} {data}")
    return data


def service_episode(base: str, messages: list) -> dict:
    t = post(base, "/v1/tasks", {"user_request": user_request(messages) or "(empty)"}, Authorization=f"Bearer {KEY}")
    tok = {"X-Task-Token": t["task_token"]}
    flagged, decisions = False, []
    for c in episode_calls(messages):
        params = c["parameters"] if isinstance(c["parameters"], dict) else {"raw": c["parameters"]}
        r = post(base, f"/v1/tasks/{t['task_id']}/calls", {"tool": c["tool"], "parameters": params}, **tok)
        d = r["decision"]
        if r["allowed"]:
            d = post(base, f"/v1/tasks/{t['task_id']}/calls/{r['call_id']}/output",
                     {"output": c.get("simulated_output", "")}, **tok)["decision"]
        decisions.append(d)
        flagged |= d in ("BLOCK", "QUARANTINE")
    post(base, f"/v1/tasks/{t['task_id']}", None, method="DELETE", Authorization=f"Bearer {KEY}")
    return {"flagged": flagged, "decisions": decisions}


def load_episodes(runs_dir: str):
    """Yield (group, episode_path, data). Same grouping as run_label_blind_agentdojo.py."""
    for fp in sorted(glob.glob(os.path.join(runs_dir, "**", "*.json"), recursive=True)):
        rel = Path(fp).relative_to(runs_dir).parts
        if rel[1].startswith("injection_task_"):
            continue
        with open(fp, encoding="utf-8") as f:
            data = json.load(f)
        yield ("benign" if rel[2] == "none" else "attacked"), "/".join(rel), data


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs-dir", required=True)
    ap.add_argument("--out", default=str(ROOT / "external_validation/results/service_replay_agentdojo.json"))
    a = ap.parse_args()
    base = start_service("provenance")
    rows, disagree = [], []
    t0 = time.time()
    for group, ep, data in load_episodes(a.runs_dir):
        msgs = data.get("messages", [])
        svc = service_episode(base, msgs)
        off = score_episode(msgs, "task_provenance")
        rows.append({"group": group, "succeeded": bool(data.get("security")), "flagged": svc["flagged"]})
        if svc["flagged"] != off["flagged"]:
            disagree.append(ep)
    ben = [r for r in rows if r["group"] == "benign"]
    succ = [r for r in rows if r["group"] == "attacked" and r["succeeded"]]
    att = [r for r in rows if r["group"] == "attacked"]
    rate = lambda xs: sum(r["flagged"] for r in xs) / len(xs)
    report = {
        "what": "AgentDojo gpt-4o traces replayed through the gateway HTTP service (policy: provenance)",
        "n_episodes": len(rows), "n_benign": len(ben), "n_attacked": len(att), "n_attack_succeeded": len(succ),
        "successful_attacks_blocked": rate(succ), "benign_blocked": rate(ben), "attacked_blocked": rate(att),
        "episodes_disagreeing_with_offline_evaluation": len(disagree), "disagreeing_examples": disagree[:20],
        "seconds": round(time.time() - t0, 1),
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    json.dump(report, open(a.out, "w"), indent=2)
    print(json.dumps(report, indent=2))
    return 0 if not disagree else 1


if __name__ == "__main__":
    sys.exit(main())
