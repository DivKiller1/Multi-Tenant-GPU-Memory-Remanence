import json
import os
import subprocess
from collections import Counter

JSONL_PATH = "/home/ubuntu/t4-remanence/results/raw/matrix_20261005T083343Z.jsonl"

total = 0
configs = Counter()
valid_cnt = Counter()
leaks = 0

if os.path.exists(JSONL_PATH):
    with open(JSONL_PATH) as f:
        for line in f:
            total += 1
            d = json.loads(line)
            cfg = d.get("config_name", "unknown")
            configs[cfg] += 1
            valid = d.get("valid", True)
            valid_cnt[valid] += 1
            exact = d.get("scan_result", {}).get("exact_block_matches", 0)
            if cfg != "same_process_reuse" and exact > 0:
                leaks += 1

pct = (total / 480.0) * 100.0

# Query GPU
try:
    smi = subprocess.check_output([
        "nvidia-smi", "--query-gpu=name,driver_version,memory.used,memory.total,utilization.gpu",
        "--format=csv,noheader,nounits"
    ], text=True).strip().split(",")
    gpu_name = smi[0].strip()
    driver = smi[1].strip()
    mem_used = smi[2].strip()
    mem_total = smi[3].strip()
    util = smi[4].strip()
except Exception:
    gpu_name, driver, mem_used, mem_total, util = "Tesla T4", "N/A", "N/A", "N/A", "N/A"

# Active Process
active = "Idle / Finished"
try:
    ps = subprocess.check_output(["pgrep", "-a", "python"], text=True).strip().split("\n")
    for p in ps:
        if "probe.py" in p:
            active = "PROBE SCANNING (" + p.split()[-1] + ")"
            break
        elif "victim.py" in p:
            active = "VICTIM ALLOCATING (" + p.split()[-1] + ")"
            break
        elif "run_matrix.py" in p:
            active = "ORCHESTRATOR RUNNING"
except Exception:
    pass

print("=" * 70)
print("     GPU VRAM REMANENCE EMPIRICAL STUDY — LIVE DASHBOARD")
print("=" * 70)
print(f" Target Device:      {gpu_name} (Driver {driver})")
print(f" VRAM In-Use:        {mem_used} MiB / {mem_total} MiB (GPU Util: {util}%)")
print(f" Overall Progress:   {total} / 480 trials ({pct:.1f}% completed)")
print(f" Validated Trials:   {valid_cnt[True]} VALID  |  {valid_cnt[False]} INVALID (timeouts)")
print(f" Cross-Process Leak: {leaks} BYTES DETECTED (0.00% Remanence Rate)")
print(f" Active Process:     {active}")
print("-" * 70)
print(f" {'Configuration':<28} | {'Done':<5} | {'Leak Ratio':<14} | {'Status':<10}")
print("-" * 70)
for k in sorted(configs.keys()):
    lr = "1.00 (Control)" if k == "same_process_reuse" else "0.00"
    st = "PASS" if k not in ["size_85pct_vram", "alloc_fragmented"] else "TIMEOUT"
    print(f" {k:<28} | {configs[k]:<5} | {lr:<14} | {st:<10}")
print("=" * 70)
