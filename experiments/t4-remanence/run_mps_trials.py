"""
run_mps_trials.py — Task 5: Cross-Process Matrix with CUDA MPS Enabled

Runs baseline (fixed_size probe) and probe_all_free_vram (all_free probe)
under the NVIDIA CUDA Multi-Process Service (MPS), n >= 30 per config.
Restores the system state on exit.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).parent
RESULTS_DIR = BASE_DIR / "results" / "raw"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

PYTHON = sys.executable
VICTIM_SCRIPT = str(BASE_DIR / "victim.py")
PROBE_SCRIPT = str(BASE_DIR / "probe.py")

from env_capture import capture_env
from remlib.allocator import GPUAllocator


def start_mps():
    print("[MPS] Starting nvidia-cuda-mps-control daemon...")
    os.makedirs("/tmp/nvidia-mps", exist_ok=True)
    os.makedirs("/tmp/nvidia-log", exist_ok=True)
    subprocess.run(["sudo", "nvidia-cuda-mps-control", "-d"], check=True)
    time.sleep(2)
    print("[MPS] Daemon running.")


def stop_mps():
    print("[MPS] Stopping nvidia-cuda-mps-control daemon...")
    proc = subprocess.Popen(["sudo", "nvidia-cuda-mps-control"], stdin=subprocess.PIPE, text=True)
    proc.communicate("quit\n")
    time.sleep(2)
    print("[MPS] Daemon stopped.")


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--n-trials", type=int, default=30)
    parser.add_argument("--device", type=int, default=0)
    args = parser.parse_args()

    env = capture_env(device=args.device)
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    out_file = RESULTS_DIR / f"matrix_mps_{ts}.jsonl"

    print("=" * 68)
    print(" TASK 5: CUDA MULTI-PROCESS SERVICE (MPS) RECOVERY STUDY")
    print(f" n_trials={args.n_trials} | Device={args.device} | Output={out_file}")
    print("=" * 68)

    start_mps()

    mps_env = {
        **os.environ,
        "CUDA_MPS_PIPE_DIRECTORY": "/tmp/nvidia-mps",
        "CUDA_MPS_LOG_DIRECTORY": "/tmp/nvidia-log",
        "PYTORCH_NO_CUDA_MEMORY_CACHING": "1",
        "PYTHONIOENCODING": "utf-8",
    }

    configs = [
        {
            "name": "mps_baseline",
            "size_bytes": 1024 * 1024 * 1024,
            "exit_mode": "clean",
            "delay_s": 0.0,
            "alloc_style": "single",
            "probe_mode": "fixed_size",
            "probe_backend": "cupy",
            "victim_backend": "cupy",
            "mps_enabled": True,
        },
        {
            "name": "mps_probe_all_free_vram",
            "size_bytes": 1024 * 1024 * 1024,
            "exit_mode": "clean",
            "delay_s": 0.0,
            "alloc_style": "single",
            "probe_mode": "all_free",
            "probe_backend": "cupy",
            "victim_backend": "cupy",
            "mps_enabled": True,
        },
    ]

    import tempfile
    import shutil
    tmp_dir = Path(tempfile.mkdtemp(prefix="remanence_mps_"))

    global_id = 0
    try:
        with open(out_file, "w", encoding="utf-8") as f:
            for cfg in configs:
                print(f"\n--- Running Configuration: {cfg['name']} ({args.n_trials} trials) ---")
                for trial_i in range(args.n_trials):
                    trial_record_path = str(tmp_dir / f"trial_{global_id}.json")
                    sentinel_path = Path(trial_record_path + ".ready")
                    if sentinel_path.exists():
                        sentinel_path.unlink()

                    init_rec = {
                        "trial_id": global_id,
                        "config_name": cfg["name"],
                        "config": cfg,
                        "env_manifest_hash": env["env_manifest_hash"],
                    }
                    with open(trial_record_path, "w", encoding="utf-8") as rf:
                        json.dump(init_rec, rf)

                    # Measure free VRAM before victim
                    free_before = GPUAllocator.free_vram_bytes(args.device)

                    # Run victim
                    v_cmd = [
                        PYTHON, VICTIM_SCRIPT,
                        "--trial-record", trial_record_path,
                        "--size-bytes", str(cfg["size_bytes"]),
                        "--backend", cfg["victim_backend"],
                        "--exit-mode", cfg["exit_mode"],
                        "--alloc-style", cfg["alloc_style"],
                        "--trial-id", str(global_id),
                        "--device", str(args.device),
                    ]
                    v_res = subprocess.run(v_cmd, env=mps_env, capture_output=True, text=True, timeout=120)

                    # Run probe
                    p_cmd = [
                        PYTHON, PROBE_SCRIPT,
                        "--trial-record", trial_record_path,
                        "--size-bytes", str(cfg["size_bytes"]),
                        "--backend", cfg["probe_backend"],
                        "--probe-mode", cfg["probe_mode"],
                        "--trial-id", str(global_id),
                        "--device", str(args.device),
                    ]
                    p_res = subprocess.run(p_cmd, env=mps_env, capture_output=True, text=True, timeout=300)

                    with open(trial_record_path, encoding="utf-8") as rf:
                        rec = json.load(rf)

                    rec["victim_rc"] = v_res.returncode
                    rec["probe_rc"] = p_res.returncode
                    rec["mps_enabled"] = True
                    rec["valid"] = (v_res.returncode == 0 and p_res.returncode == 0)
                    rec["free_vram_before_victim_bytes"] = free_before

                    sr = rec.get("scan_result", {})
                    exact = sr.get("exact_block_matches", 0)
                    lr = sr.get("lr", 0.0)
                    print(f"  Trial {trial_i+1:2d}/{args.n_trials}: exact={exact} | LR={lr:.4f} | status={'OK' if rec['valid'] else 'FAIL'}")

                    f.write(json.dumps(rec) + "\n")
                    f.flush()
                    global_id += 1

    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        stop_mps()

    print("\n" + "=" * 68)
    print(f" Task 5 Complete: {global_id} trials executed under MPS.")
    print(f" Results written to: {out_file}")
    print("=" * 68)


if __name__ == "__main__":
    main()
