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
         "exit_no_destroy_all_free": "all free VRAM", "concurrent_victim_alive": "all free VRAM"}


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
order = {"Leak (control)": 0, "No leak (guaranteed overlap)": 1, "No leak (weak evidence)": 2, "Inconclusive (timeouts)": 3}
rows.sort(key=lambda r: (r["run"] != "Oct 2026", order.get(r["verdict"], 9), r["config"]))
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
COND = {"none": "Normal server", "empty_cache": "empty_cache()", "control": "Control (A never runs)"}
for f in sorted(glob.glob(str(IP / "*.jsonl"))):
    name = Path(f).name
    if name.startswith("bench") or "smoke" in f:
        continue
    rs = jsonl(f)
    test = "Plugin reads secret as text" if name.startswith("plugin") else "Secret present in freed memory"
    iso = bool(rs[0].get("isolation", False))
    leak = sum(bool(r["secret_recovered_verbatim"]) for r in rs) if name.startswith("plugin") \
        else sum(r["secret_token_id_hits"] > 0 for r in rs)
    rows.append({"test": test, "condition": COND[rs[0]["condition"]],
                 "isolation": "TenantIsolation on" if iso else "off", "trials": len(rs),
                 "leak_trials": leak, "leak_pct": 100 * leak / len(rs),
                 "b_output_identical": sum(r["tenant_b_logits_identical"] for r in rs)})
    inputs.append(f)
rows.sort(key=lambda r: (r["test"], r["isolation"] != "off", list(COND.values()).index(r["condition"])))
write("partb", rows, inputs)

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
fg = ROOT / "external_validation/results/label_blind_agentdojo.json"
g = json.load(open(fg))
rows = []
for key, label in [("benign_vs_attacked", "Injection present vs benign"),
                   ("benign_vs_attack_succeeded", "Injection succeeded vs benign")]:
    x = g[key]
    rows.append({"comparison": label, "positives": x["n_pos"], "benign": x["n_benign"], "roc_auc": x["roc_auc"],
                 "ci_low": x["roc_auc_95ci"][0], "ci_high": x["roc_auc_95ci"][1],
                 "blocked_pct": 100 * x["tpr_policy_flag"], "benign_blocked_pct": 100 * x["fpr_policy_flag"]})
write("gateway_agentdojo", rows, [fg])
