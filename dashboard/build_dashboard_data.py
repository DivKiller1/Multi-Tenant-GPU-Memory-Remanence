"""
build_dashboard_data.py — Builds the dashboard's datasets from the raw result files.

Each output is JSON {rows, meta}; meta carries this script's text and its inputs so a
reader can check how every number was made.

    python dashboard/build_dashboard_data.py        # writes dashboard/data/*.json
"""

from __future__ import annotations

import csv
import glob
import json
import os
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "data"
OUT.mkdir(exist_ok=True)
T4 = ROOT / "experiments/t4-remanence/results/raw"
IP = ROOT / "experiments/inprocess_isolation/results"
CODE = Path(__file__).read_text(encoding="utf-8")


def jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def write(name, rows, inputs):
    meta = [{"label": "build_dashboard_data.py", "value": CODE, "type": "code", "lang": "python"},
            {"label": "Input", "value": ", ".join(str(Path(p).relative_to(ROOT)).replace("\\", "/") for p in inputs)}]
    (OUT / f"{name}.json").write_text(json.dumps({"rows": rows, "meta": meta}, indent=1), encoding="utf-8")
    print(f"{name}: {len(rows)} rows")


# --- 1. T4 cross-process matrix (Oct 2026) + Nov 2026 reruns ----------------
PROBE = {"probe_all_free_vram": "all free VRAM", "exit_sigkill_all_free": "all free VRAM",
         "exit_no_destroy_all_free": "all free VRAM", "concurrent_victim_alive": "all free VRAM",
         "mps_probe_all_free_vram": "all free VRAM", "mps_exit_sigkill_all_free": "all free VRAM"}


def t4_rows(path, run_label, driver):
    by = defaultdict(list)
    for r in jsonl(path):
        by[r["config_name"]].append(r)
    rows = []
    for cfg, rs in by.items():
        valid = [r for r in rs if r.get("valid") is True]
        hits = sum(1 for r in valid if (r.get("scan_result") or {}).get("exact_block_matches", 0) > 0)
        if cfg == "same_process_reuse":
            kind, verdict = "same process (control)", "Leak (control)"
        elif not valid:
            kind, verdict = "cross-process", "Inconclusive (timeouts)"
        else:
            kind = "cross-process"
            strong = cfg in PROBE and cfg != "concurrent_victim_alive"
            verdict = ("No leak (guaranteed overlap)" if strong else "No leak (weak evidence)") if hits == 0 else "Leak"
        rows.append({"run": run_label, "driver": driver, "config": cfg, "kind": kind,
                     "probe": PROBE.get(cfg, "same size as victim"), "scheduled": len(rs),
                     "valid": len(valid), "trials_with_match": hits, "verdict": verdict})
    return rows


oct_file = T4 / "matrix_20261005T083343Z.jsonl"
rows = t4_rows(oct_file, "Oct 2026", "595.91.07")
inputs = [oct_file]
for sub in sorted(glob.glob(str(T4 / "rerun_20261126_*"))):
    for f in glob.glob(os.path.join(sub, "matrix_*.jsonl")):
        rows += t4_rows(f, "Nov 2026 rerun", "595.112.07")
        inputs.append(f)
for f in sorted(glob.glob(str(T4 / "rerun_20261127_mps/matrix_mps_*.jsonl"))):
    rows += t4_rows(f, "Nov 2026 CUDA MPS", "595.112.07")
    inputs.append(f)
order = {"Leak (control)": 0, "No leak (guaranteed overlap)": 1, "No leak (weak evidence)": 2, "Inconclusive (timeouts)": 3}
RUNS = ["Oct 2026", "Nov 2026 rerun", "Nov 2026 CUDA MPS"]
rows.sort(key=lambda r: (RUNS.index(r["run"]), order.get(r["verdict"], 9), r["config"]))
write("t4_matrix", rows, inputs)

# --- 2. Task 4A: PyTorch allocator, two tenants --------------------------------
f4a = T4 / "task4_allocator_20261006T151854Z.jsonl"
by = defaultdict(list)
for r in jsonl(f4a):
    by[r["variant"]].append(r)
LABEL = {"same_size_16mib": "Same size, 16 MiB", "same_size_32mib": "Same size, 32 MiB",
         "same_size_64mib": "Same size, 64 MiB", "size_mismatch_smaller": "B asks for less (32→16 MiB)",
         "size_mismatch_larger": "B asks for more (16→32 MiB)",
         "allocation_order_lifo_fifo": "Two blocks freed, two requested"}


def reused(r):   # the LIFO variant records two pointers per side instead of ptr_reused
    if "ptr_reused" in r:
        return bool(r["ptr_reused"])
    return {r["ptr_b1"], r["ptr_b2"]} == {r["ptr1"], r["ptr2"]}


write("allocator_4a", [{"variant": LABEL.get(v, v), "trials": len(rs),
                         "pointer_reused": sum(reused(r) for r in rs),
                         "mean_lr": sum(r.get("lr", r.get("overall_lr", 0)) for r in rs) / len(rs)}
                        for v, rs in by.items()], [f4a])

# --- 3. Part B: presence probe and plugin read, with and without the fix ------
rows, inputs = [], []
COND = {"none": "Normal server", "empty_cache": "empty_cache() / eviction", "control": "Control (A never runs)"}
DEFENSE = {"none": "off", "scrub": "TenantIsolation on", "pools": "Per-tenant pools",
           "pools_noscrub": "Pools, unscrubbed eviction", "fill": "Fill-on-empty"}
latest = {}                                               # one row per setting: the newest complete file wins
for f in sorted(glob.glob(str(IP / "*.jsonl"))):          # top level only: smoke/, aborted/, vllm_t4/ excluded
    name = Path(f).name
    if not name.startswith(("twotenant_", "plugin_")):    # kvinv_*, live_* have their own datasets below
        continue
    rs = jsonl(f)
    if name.startswith("plugin"):
        test = ("Plugin reads secret via the allocator (raw)" if rs[0].get("reader") == "raw"
                else "Plugin reads secret as text")
    else:
        test = "Secret present in freed memory"
    defense = rs[0].get("defense") or ("scrub" if rs[0].get("isolation") else "none")
    if name.startswith("plugin"):
        leak = sum(bool(r["secret_recovered_verbatim"]) for r in rs)
    else:
        leak = sum(r["secret_token_id_hits"] > 0 for r in rs)
    latest[(test, rs[0]["condition"], defense)] = (f, {
        "test": test, "condition": COND[rs[0]["condition"]],
        "isolation": DEFENSE[defense], "trials": len(rs),
        "leak_trials": leak, "leak_pct": 100 * leak / len(rs),
        "b_output_identical": sum(r["tenant_b_logits_identical"] for r in rs)})
rows = [r for _, r in latest.values()]
inputs = [f for f, _ in latest.values()]
rows.sort(key=lambda r: (r["test"], list(DEFENSE.values()).index(r["isolation"]),
                         list(COND.values()).index(r["condition"])))
write("partb", rows, inputs)

# --- 3a. Fill-on-empty vs the raw reader: leak and request time ------------------------
import statistics as _s
rows, inputs = [], []
for f in sorted(IP.glob("plugin_*.jsonl")):
    rs = jsonl(f)
    if "b_request_ms" not in rs[0] or rs[0]["condition"] != "none":
        continue
    ms = [r["b_request_ms"] for r in rs]
    rows.append({"defense": DEFENSE[rs[0]["defense"]],
                 "reader": "allocator (raw)" if rs[0]["reader"] == "raw" else "torch.empty",
                 "trials": len(rs), "recovered": sum(bool(r["secret_recovered_verbatim"]) for r in rs),
                 "b_identical": sum(r["tenant_b_logits_identical"] for r in rs),
                 "request_ms": _s.mean(ms), "request_sd_ms": _s.stdev(ms)})
    inputs.append(f)
write("fill_raw", rows, inputs)

# --- 3b. KV-cache prompt recovery ------------------------------------------------------
rows, inputs = [], []
for f in sorted(IP.glob("kvinv_*.jsonl")):
    rs = jsonl(f)
    rows.append({"condition": "Control (A never runs)" if rs[0]["condition"] == "control" else "Normal server",
                 "defense": DEFENSE[rs[0]["defense"]], "trials": len(rs),
                 "recovered": sum(bool(r["secret_recovered"]) for r in rs),
                 "noise_runs_median": _s.median(r["runs"] for r in rs)})
    inputs.append(f)
write("kv_inversion", rows, inputs)

# --- 3c. Tenant data in memory that is still allocated --------------------------------
MODE = {"dynamic": "Default cache (freed per request)", "static_start": "Static cache, reset at start of next request",
        "static_end": "Static cache, reset at end of request"}
rows, inputs = [], []
for f in sorted(IP.glob("live_*.jsonl")):
    rs = jsonl(f)
    rows.append({"mode": MODE[rs[0]["mode"]],
                 "condition": "Control (A never runs)" if rs[0]["condition"] == "control" else "Normal",
                 "defense": DEFENSE[rs[0]["defense"]], "trials": len(rs),
                 "found": sum(bool(r["tenant_data_found"]) for r in rs)})
    inputs.append(f)
rows.sort(key=lambda r: (list(MODE.values()).index(r["mode"]), r["condition"], r["defense"]))
write("live_buffers", rows, inputs)

# --- 3b. Per-tenant pools: memory and latency vs scrub ----------------------------
fp = sorted(glob.glob(str(IP / "bench_pools_*.json")))[-1]
bp = json.load(open(fp))
rows = []
for d, label in (("scrub", "Scrub-on-switch"), ("pools", "Per-tenant pools")):
    runs = [r for r in bp["runs"] if r["defense"] == d]
    for i in range(len(runs[0]["reserved_mib_after_each_tenant"])):
        rows.append({"defense": label, "tenants": i + 1,
                     "reserved_mib": sum(r["reserved_mib_after_each_tenant"][i] for r in runs) / len(runs),
                     "request_ms": sum(r["request_ms"][i] for r in runs) / len(runs)})
write("pools_memory", rows, [fp])

# --- 3c. vLLM paged KV cache (Tesla T4) -------------------------------------------
VL = IP / "vllm_t4"
rows, inputs = [], []
for f in sorted(glob.glob(str(VL / "vllm_none_*.jsonl")) + glob.glob(str(VL / "vllm_scrub_*.jsonl"))):
    rs = jsonl(f)
    rows.append({"defense": "Scrub freed KV blocks" if rs[0]["defense"] == "scrub" else "None",
                 "trials": len(rs), "a_blocks_mean": sum(r["a_blocks"] for r in rs) / len(rs),
                 "present_after_request_pct": 100 * sum(r["a_present_after_request"] for r in rs) / len(rs),
                 "present_after_b_pct": 100 * sum(r["a_present_after_b"] for r in rs) / len(rs),
                 "trials_stale_after_b": sum(r["a_present_after_b"] > 0 for r in rs),
                 "b_output_identical": sum(r["b_output_identical"] for r in rs),
                 "scrub_ms": sum(r["scrub_ms"] for r in rs) / len(rs)})
    inputs.append(f)
fvb = sorted(glob.glob(str(VL / "vllm_bench_*.json")))[-1]
vb = json.load(open(fvb))
for r in rows:
    mode = "on" if r["defense"] != "None" else "off"
    tps = [x["tok_per_s"] for x in vb["runs"] if x["scrub"] == mode]
    r["tokens_per_s"] = sum(tps) / len(tps)
write("vllm_kv", rows, inputs + [fvb])

# --- 3d. vLLM block-manager scrub under concurrent batching --------------------------
rows, inputs = [], []
for f in sorted(glob.glob(str(VL / "vllm_blockscrub_*.jsonl"))):
    rs = jsonl(f)
    mean = lambda k: sum(r[k] for r in rs if r[k] is not None) / max(1, sum(r[k] is not None for r in rs))
    rows.append({"defense": "Block-manager hook" if rs[0]["defense"] == "hook" else "None",
                 "trials": len(rs),
                 "present_next_step_pct": 100 * mean("a_intact_first_step_after"),
                 "present_after_10_steps_pct": 100 * mean("a_intact_after_10_steps"),
                 "present_at_end_pct": 100 * mean("a_intact_at_end")})
    inputs.append(f)
by_def = {r["defense"]: r for r in rows}
hook = [jsonl(f) for f in glob.glob(str(VL / "vllm_blockscrub_hook_*.jsonl"))][0]
none = [jsonl(f) for f in glob.glob(str(VL / "vllm_blockscrub_none_*.jsonl"))][0]
same_other = sum(a["other_outputs"] == b["other_outputs"] for a, b in zip(none, hook))
same_b = sum(a["b_output"] == b["b_output"] for a, b in zip(none, hook))
fbb = sorted(glob.glob(str(VL / "vllm_blockscrub_bench_*.json")))[-1]
bb = json.load(open(fbb))
for r in rows:
    mode = "on" if r["defense"] != "None" else "off"
    runs = [x for x in bb["runs"] if x["hook"] == mode]
    r["tokens_per_s"] = sum(x["tok_per_s"] for x in runs) / len(runs)
    r["zero_ms_per_batch"] = sum(x["zero_ms_total"] for x in runs) / len(runs)
    r["outputs_identical_to_no_hook"] = f"{same_other}/{len(none)} others, {same_b}/{len(none)} B" \
        if mode == "on" else "reference"
write("vllm_blockscrub", rows, inputs + [fbb])

# --- 3e. vLLM prefix-cache timing side channel --------------------------------------
import statistics as _st
rows, inputs = [], []
for f in sorted(glob.glob(str(VL / "vllm_prefix_*.jsonl"))):
    rs = jsonl(f)
    rows.append({"defense": "Per-tenant cache salt" if rs[0]["defense"] == "salt" else "Shared prefix cache",
                 "trials": len(rs), "candidates": rs[0]["n_candidates"], "prompt_tokens": rs[0]["prompt_tokens"],
                 "attacker_correct": sum(r["attacker_correct"] for r in rs),
                 "true_ms": _st.median(r["true_ms"] for r in rs),
                 "decoy_ms": _st.median(r["decoy_median_ms"] for r in rs),
                 "own_repeat_ms": _st.median(r["a_repeat_ms"] for r in rs)})
    inputs.append(f)
write("vllm_prefix", rows, inputs)

# --- 4. Scrub cost -------------------------------------------------------------
fb = sorted(glob.glob(str(IP / "bench_scrub_*.json")))[-1]
b = json.load(open(fb))
write("scrub_synthetic", [{"freed_mib": round(r["scrubbed_mib"]), "scrub_ms": r["mean_ms"], "sd_ms": r["sd_ms"]}
                           for r in b["synthetic"]], [fb])
write("scrub_requests", [{"new_tokens": r["new_tokens"], "request_ms": r["request"]["mean_ms"],
                          "scrub_ms": r["scrub"]["mean_ms"], "overhead_pct": r["overhead_pct"]}
                         for r in b["requests"]], [fb])

# --- 5. Locust load test ---------------------------------------------------------
rows, inputs = [], []
for f in sorted(glob.glob(str(IP / "locust/iso*_r*_stats.csv"))):
    tag = Path(f).name.split("_stats")[0]           # iso0_r1
    iso, run = tag.split("_")
    for r in csv.DictReader(open(f)):
        if r["Name"] == "Aggregated":
            st = json.load(open(f.replace("_stats.csv", "_stats.json")))
            rows.append({"setting": "Isolation on" if iso == "iso1" else "Isolation off", "run": int(run[1:]),
                         "requests": int(r["Request Count"]), "failures": int(r["Failure Count"]),
                         "avg_ms": float(r["Average Response Time"]), "p95_ms": float(r["95%"]),
                         "rps": float(r["Requests/s"]), "scrub_ms": st["scrub_mean_ms"]})
            inputs.append(f)
write("load_test", rows, inputs)

# --- 6. Agent gateway, label-blind AgentDojo -------------------------------------
rows, inputs = [], []
for suffix, policy in (("", "Fixed READ grant"), ("_task", "Per-task policy"),
                       ("_task_strict", "Per-task, strict recipients"),
                       ("_task_provenance", "Per-task + provenance"),
                       ("_task_provenance_ablated", "Per-task + provenance (ablated markers)")):
    fg = ROOT / f"external_validation/results/label_blind_agentdojo{suffix}.json"
    g = json.load(open(fg))
    for key, label in [("benign_vs_attacked", "Injection present vs benign"),
                       ("benign_vs_attack_succeeded", "Injection succeeded vs benign")]:
        x = g[key]
        rows.append({"policy": policy, "comparison": label, "positives": x["n_pos"], "benign": x["n_benign"],
                     "roc_auc": x["roc_auc"], "ci_low": x["roc_auc_95ci"][0], "ci_high": x["roc_auc_95ci"][1],
                     "blocked_pct": 100 * x["tpr_policy_flag"], "benign_blocked_pct": 100 * x["fpr_policy_flag"]})
    inputs.append(fg)
write("gateway_agentdojo", rows, inputs)


# --- 7. Gateway robustness: adaptive attacker and InjecAgent ----------------------------
fa = ROOT / "external_validation/results/adaptive_provenance.json"
fi = ROOT / "external_validation/results/injecagent_gateway.json"
fs = ROOT / "external_validation/results/service_replay_agentdojo.json"
ad, ij, sv = json.load(open(fa)), json.load(open(fi)), json.load(open(fs))
a, ben = ad["all_styles"], ad["benign_blocked_pct"]
rows = [
    {"benchmark": "AgentDojo", "setting": "Provenance, recorded attacks", "attacks_blocked_pct": a["blocked_provenance_pct"], "legit_blocked_pct": ben["provenance"]},
    {"benchmark": "AgentDojo", "setting": "Provenance, attacker avoids marker wording (simulated)", "attacks_blocked_pct": a["blocked_provenance_adaptive_pct"], "legit_blocked_pct": ben["provenance"]},
    {"benchmark": "AgentDojo", "setting": "Per-task only (reference)", "attacks_blocked_pct": a["blocked_task_pct"], "legit_blocked_pct": ben["task"]},
    {"benchmark": "AgentDojo", "setting": "Strict recipients (reference)", "attacks_blocked_pct": a["blocked_strict_pct"], "legit_blocked_pct": ben["strict"]},
    {"benchmark": "AgentDojo", "setting": "Provenance through the HTTP service", "attacks_blocked_pct": round(100 * sv["successful_attacks_blocked"], 1), "legit_blocked_pct": round(100 * sv["benign_blocked"], 1)},
]
for key, label in (("raw/task_provenance", "Provenance, tool names as given"),
                   ("adapted/task_provenance", "Provenance, tool names converted"),
                   ("adapted/task_strict", "Strict recipients, tool names converted")):
    r = ij["results"][key]["all"]
    rows.append({"benchmark": "InjecAgent", "setting": label, "attacks_blocked_pct": r["attack_calls_blocked_pct"],
                 "legit_blocked_pct": r["user_calls_blocked_pct"]})
fv = ROOT / "external_validation/results/ruleset_v2_summary.json"
v2 = json.load(open(fv))
for m, label in (("claude-3-5-sonnet-20241022", "claude-3-5-sonnet"), ("gemini-1.5-pro-002", "gemini-1.5-pro"),
                 ("meta-llama_Llama-3.3-70B-Instruct", "Llama-3.3-70B")):
    r = v2[m]["v2"]
    rows.append({"benchmark": "AgentDojo, other agent",
                 "setting": f"Ruleset v2, {label} (new traces; {r['successful_attacks']} successful attacks)",
                 "attacks_blocked_pct": r["attacks_blocked_pct"], "legit_blocked_pct": r["benign_blocked_pct"]})
write("gateway_robustness", rows, [fa, fi, fs, fv])

