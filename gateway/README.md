# Agent tool-call gateway

Checks every tool call an LLM agent makes, before it runs, against a policy planned from the user's own request. Tool outputs are scanned before the model sees them.

| File | Role |
|---|---|
| `service.py` | HTTP service: tenants with API keys, one session per task, server-side privileges |
| `policy_planner.py` | Per-task policy from the user's request; strict recipients; argument provenance |
| `tool_gateway.py` | Per-call checks (scope, privilege, identity, behaviour score), PERAI cost check |
| `rvs.py`, `perai.py` | Output scan for sensitive data; cost estimate |
| `demo_gateway.py` | Live demo with a scripted agent (four scenes) |
| `test_service.py` | 19 security tests against a running server |
| `main.py` | `uvicorn gateway.main:app` entry point (re-exports `service.app`) |
| `admission_gate.py`, `cpsi.py`, `stub_agent.py` | Earlier design (cross-plane score), withdrawn; kept for history |

## How a task flows

```
application (tenant API key)          agent (task token only)               gateway
──────────────────────────────        ───────────────────────               ───────
POST /v1/tasks {user_request}  ───────────────────────────────────────────▶ plan policy from the request
                               ◀─── task_id, task_token, allowed writes
                                      POST /v1/tasks/{id}/calls {tool,…} ─▶ ALLOW / WARN / BLOCK
                                      (run the tool if allowed)
                                      POST …/calls/{call}/output {output} ─▶ scan; QUARANTINE or deliver;
                                                                             record as data for provenance
```

* **Two credentials.** Only the application, which holds the tenant key, can register a task. The agent gets a token valid for that task only, so a hijacked agent cannot start a task with a broader request.
* **Identity is server-side.** Tenant, namespace and privilege come from the tenant configuration. The privilege a tool needs is derived from its name. A request body that tries to set any of these is rejected (HTTP 422).
* **Isolation.** Each task has its own session. Another tenant's key or token gets 404 for it, whether or not it exists.
* **Limits.** Tasks expire after an hour (`GATEWAY_TASK_TTL_S`); at most 1,000 open tasks per tenant and 500 calls per task.

## Run

```bash
python -m gateway.service --new-key acme          # prints a key and its config entry
GATEWAY_TENANTS_FILE=tenants.json uvicorn gateway.main:app --port 8000
python gateway/test_service.py                    # 19 security tests
python gateway/demo_gateway.py                    # demo, starts its own gateway
docker compose -f deployment/docker/docker-compose.yaml up --build   # gateway + demo in containers
```

The demo tenant file `deployment/docker/tenants.demo.json` matches keys published in `docker-compose.yaml`. Use it for the demo only.

## What it achieves, and where it fails

| Measurement | Result | Source |
|---|---|---|
| AgentDojo (gpt-4o traces), provenance policy | 86.2% of 1,936 successful attacks blocked; 16.5% of 97 benign tasks blocked | `external_validation/results/label_blind_agentdojo_task_provenance.json` |
| Same traces replayed through this HTTP service | identical decisions in all 6,872 episodes | `external_validation/results/service_replay_agentdojo.json` |
| Attacker who avoids the instruction phrases provenance looks for (simulated, worst case) | 86.2% → **70.1%** blocked (per-task alone: 67.9%) | `external_validation/results/adaptive_provenance.json` |
| AgentDojo attack styles with no such phrases (real) | `direct`: 56.5% (= per-task); strict recipients: 95.7% | same |
| InjecAgent, rules unchanged | raw tool names: every call blocked, the user's own included | `external_validation/results/injecagent_gateway.json` |
| Ruleset v2, held-out AgentDojo agents (claude-3-5-sonnet, gemini-1.5-pro, Llama-3.3-70B) | attacks blocked 71.4% / 86.0% / 85.0%, benign 14.4% / 12.4% / 16.5%; passes criteria fixed beforehand, but one extra benign block ("send ... via email") and the benign tasks are the same for every agent | `external_validation/results/ruleset_v2_summary.json`, `RULESET_V2.md` |
| InjecAgent, tool-name converter only | attacker calls blocked 94.3% (provenance), 100% (strict); user's own calls blocked 5.9% | same |

So argument provenance mostly works by spotting instruction-like wording around a recipient. An attacker who writes the injection as plain data gets past it, and the policy falls back to the plain per-task policy. Strict mode (every recipient must be named in the request) does not depend on wording, but blocks about a third of benign AgentDojo tasks.

## Options per tenant (server-side configuration)

| Option | Effect |
|---|---|
| `ruleset: "v2"` | Fixes two rule bugs found by the InjecAgent check (see `RULESET_V2.md`). Default `v1` reproduces every published number |
| `on_violation: "confirm"` | A call the *policy* would block (a write the request did not ask for, a recipient or URL nobody supplied) waits for the user instead. Only the application holding the tenant key can approve (`POST .../calls/{id}/decision`); the agent's token cannot. Cross-tenant, cost and behaviour-score blocks can never be confirmed |
| `tools: [...]` | The server's own MCP tool list. `readOnlyHint` / `destructiveHint` override name-based guessing. Never taken from the agent |
| `exfil: true` | Heuristic check on read tools: a URL or query argument that carries identifier-like data seen earlier, or a long encoded blob, is treated as a violation |

Exfiltration check, measured (`external_validation/exfil_check.py`): 0 of 97 benign AgentDojo episodes flagged. On generated
cases it catches an identifier in a query, path or host name and base64 of a long secret (100% each) and misses hex, data
without digits, data split into short pieces and short encodings (0%); it also flags a legitimate lookup by an identifier
the agent just read (100%). It is a heuristic with known holes, not a defence. The generated cases test mechanism, not
detection quality.

Not yet done: a live model behind the gateway (so the replays assume the agent's recorded calls), an MCP proxy for real agents, and persistence of sessions across restarts.
