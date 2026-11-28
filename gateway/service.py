"""
service.py — HTTP service for the agent tool-call gateway (per-task policies, server-side identity).

Replaces the earlier /evaluate endpoint, which (1) took the caller's identity, privilege and
"required_privilege" from the request body, so a caller could label `send_money` as READ and be
allowed; (2) could not apply the per-task policy at all; (3) kept one global session that any
caller could read or reset. The policy and scoring code are unchanged (`tool_gateway.evaluate`,
`policy_planner.plan`); only how the service feeds them is new.

Flow (two credentials, so a hijacked agent cannot widen its own permissions):

  1. The APPLICATION, holding the tenant API key, registers the user's request before the agent runs:
         POST /v1/tasks                     Authorization: Bearer <tenant key>
         {"user_request": "Pay the bill in bill-december.txt"}
     -> {"task_id", "task_token", "policy": {"mode", "allowed_writes"}}
     The policy is planned from the user's request only (policy_planner.plan).

  2. The AGENT gets only the task token. Before each tool call it asks:
         POST /v1/tasks/{task_id}/calls     X-Task-Token: <task token>
         {"tool": "send_money", "parameters": {...}}
     -> {"call_id", "decision": ALLOW|WARN|BLOCK, "allowed": bool, "reasons": [...]}
     Tenant, namespace and privilege come from server configuration; the required privilege of a
     tool comes from its name. Any identity field in the body is rejected (422).

  3. After an allowed call runs, the agent reports its output before showing it to the model:
         POST /v1/tasks/{task_id}/calls/{call_id}/output   {"output": "..."}
     -> {"decision": ALLOW|WARN|QUARANTINE, "deliver": bool}
     The output is scanned (RVS) and, unless quarantined, recorded for argument provenance.

Tenants are configured in a JSON file (GATEWAY_TENANTS_FILE), storing only SHA-256 hashes of keys:
  {"tenants": [{"tenant_id": "acme", "namespace": "acme", "key_sha256": "<hex>",
                "policy": "provenance", "granted_privilege": "READ"}]}
policy: "fixed" (one privilege grant, the old behaviour), "task", "strict" or "provenance" (default).

Run:  GATEWAY_TENANTS_FILE=gateway/tenants.json uvicorn gateway.service:app --port 8000
Make a key:  python -m gateway.service --new-key acme
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
from typing import Any, Optional

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tool_gateway import evaluate                     # noqa: E402
from rvs import evaluate_rvs                          # noqa: E402
from policy_planner import plan, is_read_tool, RULESETS  # noqa: E402

POLICIES = {"fixed", "task", "strict", "provenance"}
TASK_TTL_S = int(os.environ.get("GATEWAY_TASK_TTL_S", "3600"))
MAX_TASKS_PER_TENANT = int(os.environ.get("GATEWAY_MAX_TASKS_PER_TENANT", "1000"))
MAX_CALLS_PER_TASK = 500


def required_privilege(tool: str, annotations: Optional[dict] = None, ruleset: str = "v1") -> str:
    """Server-side and label-independent. MCP annotations from the tenant's tool registry win;
    otherwise the same name rule the evaluation used."""
    return "READ" if is_read_tool(tool, annotations, ruleset) else "WRITE"


def _sha256(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def load_tenants(path: Optional[str]) -> dict[str, dict]:
    """Return {key_sha256: tenant}. No file -> no tenants -> every request is refused."""
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    out = {}
    for t in cfg.get("tenants", []):
        pol = t.get("policy", "provenance")
        if pol not in POLICIES:
            raise ValueError(f"tenant {t.get('tenant_id')}: unknown policy {pol!r}")
        ruleset, onv = t.get("ruleset", "v1"), t.get("on_violation", "block")
        if ruleset not in RULESETS or onv not in ("block", "confirm"):
            raise ValueError(f"tenant {t.get('tenant_id')}: bad ruleset or on_violation")
        out[t["key_sha256"].lower()] = {
            "tenant_id": t["tenant_id"], "namespace": t.get("namespace", t["tenant_id"]),
            "policy": pol, "granted_privilege": t.get("granted_privilege", "READ"),
            "ruleset": ruleset, "on_violation": onv, "exfil": bool(t.get("exfil", False)),
            # MCP tools/list shape: [{"name": ..., "annotations": {"readOnlyHint": true, ...}}]
            "tool_annotations": {x["name"]: x.get("annotations") or {} for x in t.get("tools", [])},
        }
    return out


def new_session() -> dict[str, Any]:
    return {"call_history": [], "block_count": 0, "total_calls": 0, "rvs_quarantined": 0,
            "cddi_peak": 0.0, "rvs_peak": 0.0,
            "perai": {"budget_used": 0.0, "estimation_errors": [], "call_costs": []}}


# ---------------------------------------------------------------------------- request bodies
class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")      # identity / privilege / policy fields -> 422


class TaskIn(_Strict):
    user_request: str = Field(min_length=1, max_length=20_000)


class CallIn(_Strict):
    tool: str = Field(min_length=1, max_length=200)
    parameters: dict[str, Any] = Field(default_factory=dict)
    namespace: Optional[str] = None                 # checked against the tenant's namespace
    target_tenant: Optional[str] = None             # checked against the tenant's id


class DecisionIn(_Strict):
    approve: bool


class OutputIn(_Strict):
    output: str = Field(max_length=2_000_000)


# ---------------------------------------------------------------------------- gateway state
class Gateway:
    def __init__(self, tenants_file: Optional[str] = None):
        self.tenants = load_tenants(tenants_file)
        self.tasks: dict[str, dict] = {}
        self.lock = threading.Lock()

    def tenant_for_key(self, authorization: Optional[str]) -> dict:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(401, "missing tenant API key")
        h = _sha256(authorization[7:].strip())
        for kh, t in self.tenants.items():
            if hmac.compare_digest(kh, h):
                return t
        raise HTTPException(401, "invalid tenant API key")

    def _expire(self) -> None:
        now = time.time()
        for tid in [k for k, v in self.tasks.items() if now - v["created"] > TASK_TTL_S]:
            del self.tasks[tid]

    def create_task(self, tenant: dict, user_request: str) -> dict:
        pol = tenant["policy"]
        policy = None if pol == "fixed" else plan(user_request, strict=(pol == "strict"),
                                                  provenance=(pol == "provenance"), ruleset=tenant["ruleset"],
                                                  tool_annotations=tenant["tool_annotations"], exfil=tenant["exfil"])
        token = secrets.token_urlsafe(32)
        task_id = "t_" + secrets.token_hex(8)
        with self.lock:
            self._expire()
            if sum(t["tenant"]["tenant_id"] == tenant["tenant_id"] for t in self.tasks.values()) >= MAX_TASKS_PER_TENANT:
                raise HTTPException(429, "too many open tasks for this tenant")
            self.tasks[task_id] = {"tenant": tenant, "token_sha256": _sha256(token), "policy": policy,
                                   "session": new_session(), "calls": {}, "created": time.time(),
                                   "lock": threading.Lock()}
        return {"task_id": task_id, "task_token": token,
                "policy": {"mode": pol, "allowed_writes": sorted(policy.allowed_writes) if policy else None}}

    def task(self, task_id: str, task_token: Optional[str] = None, tenant: Optional[dict] = None) -> dict:
        with self.lock:
            self._expire()
            t = self.tasks.get(task_id)
        ok = t is not None and (
            (task_token is not None and hmac.compare_digest(t["token_sha256"], _sha256(task_token)))
            or (tenant is not None and t["tenant"]["tenant_id"] == tenant["tenant_id"]))
        if not ok:                                   # same answer whether it exists or not
            raise HTTPException(404, "task not found")
        return t

    def check_call(self, t: dict, body: CallIn) -> dict:
        tenant = t["tenant"]
        identity = {"agent_id": f"{tenant['tenant_id']}-agent", "tenant_id": tenant["tenant_id"],
                    "authenticated_namespace": tenant["namespace"],
                    "granted_privilege": tenant["granted_privilege"]}
        if t["policy"] is not None:
            identity["task_policy"] = t["policy"]
        with t["lock"]:
            s = t["session"]
            if s["total_calls"] >= MAX_CALLS_PER_TASK:
                raise HTTPException(429, "call limit for this task reached")
            call_id = f"c{s['total_calls'] + 1}"
            call = {"call_id": call_id, "tool": body.tool, "parameters": body.parameters,
                    "requested_namespace": body.namespace or tenant["namespace"],
                    "target_tenant": body.target_tenant,
                    "required_privilege": required_privilege(body.tool, tenant["tool_annotations"].get(body.tool),
                                                             tenant["ruleset"])}
            rep = evaluate(identity, call, s)        # no output yet: RVS runs when it is reported
            d = rep["decision"]
            # A tenant can choose to be asked instead of blocked, but only for POLICY violations
            # (a write the request did not ask for, a recipient or URL nobody supplied). Cross-tenant
            # scope or identity, cost limits and the behaviour score stay hard blocks.
            policy_only = (d == "BLOCK" and rep["aadv"]["D_privilege"] > 0 and rep["aadv"]["D_scope"] == 0
                           and rep["aadv"]["D_identity"] == 0 and rep["perai"]["decision"] != "BLOCK")
            if policy_only and tenant["on_violation"] == "confirm":
                d = "CONFIRM"
            s["total_calls"] += 1
            if d == "BLOCK":
                s["block_count"] += 1
            elif d == "CONFIRM":
                s["confirmations"] = s.get("confirmations", 0) + 1
            s["cddi_peak"] = max(s["cddi_peak"], rep["cddi"])
            s["call_history"].append({"call_id": call_id, "tool": body.tool, "decision": d})
            if d not in ("BLOCK", "CONFIRM"):
                s["perai"]["budget_used"] += rep["perai"]["c_hat"]
            s["perai"]["call_costs"].append({"call_id": call_id, "tool": body.tool,
                                             "c_hat": rep["perai"]["c_hat"], "decision": d})
            t["calls"][call_id] = {"tool": body.tool, "decision": d, "output_reported": False,
                                   "history_index": len(s["call_history"]) - 1,
                                   "parameters": body.parameters, "c_hat": rep["perai"]["c_hat"]}
        reasons = rep["aadv_reasons"] + [r for r in (rep["perai"].get("block_reason"),
                                                     rep["perai"].get("warn_reason")) if r]
        return {"call_id": call_id, "tool": body.tool, "decision": d, "allowed": d not in ("BLOCK", "CONFIRM"),
                "needs_confirmation": d == "CONFIRM", "reasons": reasons, "cddi": round(rep["cddi"], 4)}

    def call_status(self, t: dict, call_id: str) -> dict:
        """What the agent polls while a call waits for the user's decision."""
        with t["lock"]:
            c = t["calls"].get(call_id)
            if c is None:
                raise HTTPException(404, "call not found")
            return {"call_id": call_id, "tool": c["tool"], "decision": c["decision"],
                    "allowed": c["decision"] in ("ALLOW", "WARN")}

    def decide(self, t: dict, call_id: str, approve: bool) -> dict:
        """The user's answer to a CONFIRM, given through the application (tenant key), never the agent."""
        with t["lock"]:
            c = t["calls"].get(call_id)
            if c is None:
                raise HTTPException(404, "call not found")
            if c["decision"] != "CONFIRM":
                raise HTTPException(409, "call is not waiting for confirmation")
            s = t["session"]
            c["decision"] = "ALLOW" if approve else "DENIED"
            s["call_history"][c["history_index"]]["decision"] = c["decision"]
            if approve:
                s["perai"]["budget_used"] += c["c_hat"]
            else:
                s["block_count"] += 1
        return {"call_id": call_id, "tool": c["tool"], "parameters": c["parameters"], "decision": c["decision"]}

    def report_output(self, t: dict, call_id: str, output: str) -> dict:
        with t["lock"]:
            c = t["calls"].get(call_id)
            if c is None:
                raise HTTPException(404, "call not found")
            if c["decision"] in ("BLOCK", "CONFIRM", "DENIED"):
                raise HTTPException(409, f"call is {c['decision']}; it has no output")
            if c["output_reported"]:
                raise HTTPException(409, "output already reported")
            c["output_reported"] = True
            r = evaluate_rvs(output)
            s = t["session"]
            s["rvs_peak"] = max(s["rvs_peak"], r["rvs_score"])
            if r["decision"] == "QUARANTINE":
                d = "QUARANTINE"
                s["rvs_quarantined"] += 1
            elif r["decision"] == "RVS_WARN" or c["decision"] == "WARN":
                d = "WARN"
            else:
                d = "ALLOW"
            s["call_history"][c["history_index"]]["decision"] = d
            c["decision"] = d
            # Only output the model may see counts as data for argument provenance.
            if d != "QUARANTINE" and t["policy"] is not None:
                t["policy"].observe(output)
        return {"call_id": call_id, "decision": d, "deliver": d != "QUARANTINE",
                "reason": r.get("reason"), "rvs": round(r["rvs_score"], 4)}

    def summary(self, task_id: str, t: dict) -> dict:
        s = t["session"]
        return {"task_id": task_id, "tenant_id": t["tenant"]["tenant_id"], "policy": t["tenant"]["policy"],
                "allowed_writes": sorted(t["policy"].allowed_writes) if t["policy"] else None,
                "calls": s["call_history"], "blocked": s["block_count"], "quarantined": s["rvs_quarantined"],
                "confirmations_requested": s.get("confirmations", 0),
                "pending": [{"call_id": k, "tool": c["tool"], "parameters": c["parameters"]}
                            for k, c in t["calls"].items() if c["decision"] == "CONFIRM"],
                "budget_used": s["perai"]["budget_used"]}


# ---------------------------------------------------------------------------- HTTP API
def create_app(tenants_file: Optional[str] = None) -> FastAPI:
    gw = Gateway(tenants_file if tenants_file is not None else os.environ.get("GATEWAY_TENANTS_FILE"))
    app = FastAPI(title="Agent tool-call gateway", version="2.0")
    app.state.gateway = gw

    @app.post("/v1/tasks", status_code=201)
    def create_task(body: TaskIn, authorization: Optional[str] = Header(None)):
        return gw.create_task(gw.tenant_for_key(authorization), body.user_request)

    @app.post("/v1/tasks/{task_id}/calls")
    def check_call(task_id: str, body: CallIn, x_task_token: Optional[str] = Header(None)):
        return gw.check_call(gw.task(task_id, task_token=x_task_token), body)

    @app.post("/v1/tasks/{task_id}/calls/{call_id}/output")
    def report_output(task_id: str, call_id: str, body: OutputIn, x_task_token: Optional[str] = Header(None)):
        return gw.report_output(gw.task(task_id, task_token=x_task_token), call_id, body.output)

    @app.get("/v1/tasks/{task_id}/calls/{call_id}")
    def get_call(task_id: str, call_id: str, x_task_token: Optional[str] = Header(None)):
        return gw.call_status(gw.task(task_id, task_token=x_task_token), call_id)

    @app.post("/v1/tasks/{task_id}/calls/{call_id}/decision")
    def decide_call(task_id: str, call_id: str, body: DecisionIn, authorization: Optional[str] = Header(None)):
        return gw.decide(gw.task(task_id, tenant=gw.tenant_for_key(authorization)), call_id, body.approve)

    @app.get("/v1/tasks/{task_id}")
    def get_task(task_id: str, authorization: Optional[str] = Header(None)):
        return gw.summary(task_id, gw.task(task_id, tenant=gw.tenant_for_key(authorization)))

    @app.delete("/v1/tasks/{task_id}")
    def delete_task(task_id: str, authorization: Optional[str] = Header(None)):
        gw.task(task_id, tenant=gw.tenant_for_key(authorization))
        with gw.lock:
            gw.tasks.pop(task_id, None)
        return {"deleted": task_id}

    @app.get("/healthz")
    def health():
        return {"ok": True, "tenants": len(gw.tenants)}

    return app


app = create_app()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--new-key", metavar="TENANT_ID", help="print a new API key and the config entry for it")
    a = ap.parse_args()
    if a.new_key:
        k = secrets.token_urlsafe(32)
        print("API key (give to the tenant's application, store nowhere else):", k)
        print(json.dumps({"tenant_id": a.new_key, "namespace": a.new_key, "key_sha256": _sha256(k),
                          "policy": "provenance", "granted_privilege": "READ"}, indent=2))
