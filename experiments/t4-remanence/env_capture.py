"""
env_capture.py — Environment manifest generator

Captures a reproducible JSON snapshot of the GPU/software environment.
This manifest is attached (by hash reference) to every trial record.

Fields captured:
  - gpu_name, gpu_uuid: from nvidia-smi
  - driver_version: from nvidia-smi
  - cuda_runtime_version: from torch.version.cuda or cupy.cuda.runtime.runtimeGetVersion()
  - cuda_driver_version: from nvidia-smi
  - pytorch_version: torch.__version__ if installed
  - cupy_version: cupy.__version__ if installed
  - persistence_mode: nvidia-smi -q field
  - ecc_state: nvidia-smi -q field
  - compute_mode: nvidia-smi -q field
  - mig_state: nvidia-smi -q MIG field
  - kernel_version: uname -r
  - instance_type: AWS IMDSv2 if reachable, otherwise "local"
  - git_commit: git rev-parse HEAD
  - timestamp_utc: ISO 8601
  - env_manifest_hash: SHA-256 of the JSON (excluding this field)

Usage:
    python env_capture.py [--out path/to/env.json]
    # or
    from env_capture import capture_env
    manifest = capture_env()
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
import time
import argparse
from typing import Any, Dict, Optional


def _run(cmd: list[str], timeout: int = 10) -> str:
    """Run a subprocess and return stdout, or empty string on error."""
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return result.stdout.strip()
    except Exception:
        return ""


def _nvidia_smi_query(fields: list[str], device: int = 0) -> dict[str, str]:
    """Query nvidia-smi for a list of fields on a specific GPU."""
    field_str = ",".join(fields)
    out = _run([
        "nvidia-smi",
        f"--query-gpu={field_str}",
        "--format=csv,noheader,nounits",
        f"--id={device}",
    ])
    if not out:
        return {f: "unavailable" for f in fields}
    values = [v.strip() for v in out.split(",")]
    return dict(zip(fields, values))


def _nvidia_smi_full_query() -> str:
    """Return full nvidia-smi -q output for one device."""
    return _run(["nvidia-smi", "-q", "--id=0"])


def _parse_field(smi_q: str, field: str) -> str:
    """Extract a named field from nvidia-smi -q output."""
    for line in smi_q.splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            if k.strip().lower() == field.lower():
                return v.strip()
    return "unavailable"


def _aws_instance_type() -> str:
    """Try AWS IMDSv2 to get instance type; returns 'local' if not on AWS."""
    try:
        import urllib.request
        # Get IMDSv2 token
        token_req = urllib.request.Request(
            "http://169.254.169.254/latest/api/token",
            headers={"X-aws-ec2-metadata-token-ttl-seconds": "21600"},
            method="PUT",
        )
        with urllib.request.urlopen(token_req, timeout=2) as r:
            token = r.read().decode()

        meta_req = urllib.request.Request(
            "http://169.254.169.254/latest/meta-data/instance-type",
            headers={"X-aws-ec2-metadata-token": token},
        )
        with urllib.request.urlopen(meta_req, timeout=2) as r:
            return r.read().decode()
    except Exception:
        return "local"


def _git_commit() -> str:
    return _run(["git", "rev-parse", "HEAD"]) or "unknown"


def _pytorch_info() -> dict[str, str]:
    try:
        import torch
        return {
            "pytorch_version": torch.__version__,
            "cuda_runtime_version": torch.version.cuda or "unknown",
            "cuda_available": str(torch.cuda.is_available()),
            "torch_cuda_device_count": str(torch.cuda.device_count()),
        }
    except ImportError:
        return {
            "pytorch_version": "not_installed",
            "cuda_runtime_version": "unknown",
            "cuda_available": "false",
            "torch_cuda_device_count": "0",
        }


def _cupy_info() -> dict[str, str]:
    try:
        import cupy
        return {
            "cupy_version": cupy.__version__,
            "cupy_cuda_version": str(cupy.cuda.runtime.runtimeGetVersion()),
        }
    except ImportError:
        return {"cupy_version": "not_installed", "cupy_cuda_version": "unknown"}


def capture_env(device: int = 0) -> dict[str, Any]:
    """
    Capture a full environment manifest for the experiment.

    Parameters
    ----------
    device : int
        CUDA device index to query (default 0).

    Returns
    -------
    dict with all environment fields and an env_manifest_hash.
    """
    timestamp_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    # nvidia-smi structured query
    smi_fields = [
        "name",
        "uuid",
        "driver_version",
        "compute_mode",
        "ecc.errors.corrected.volatile.total",
    ]
    smi = _nvidia_smi_query(smi_fields, device=device)
    smi_q = _nvidia_smi_full_query()

    manifest: dict[str, Any] = {
        "timestamp_utc": timestamp_utc,
        "gpu_name": smi.get("name", "unavailable"),
        "gpu_uuid": smi.get("uuid", "unavailable"),
        "driver_version": smi.get("driver_version", "unavailable"),
        "compute_mode": smi.get("compute_mode", "unavailable"),
        "ecc_errors_volatile": smi.get(
            "ecc.errors.corrected.volatile.total", "unavailable"
        ),
        # Parsed from full -q output
        "persistence_mode": _parse_field(smi_q, "Persistence Mode"),
        "ecc_state": _parse_field(smi_q, "ECC Mode"),
        "mig_state": _parse_field(smi_q, "MIG Mode"),
        "cuda_driver_version": _parse_field(smi_q, "CUDA Version"),
        # Python/framework versions
        **_pytorch_info(),
        **_cupy_info(),
        # System
        "python_version": sys.version,
        "platform": platform.platform(),
        "kernel_version": _run(["uname", "-r"]) or platform.release(),
        "hostname": platform.node(),
        # AWS / git
        "instance_type": _aws_instance_type(),
        "git_commit": _git_commit(),
        "device_index": device,
        # Runtime env vars relevant to experiment
        "PYTORCH_NO_CUDA_MEMORY_CACHING": os.environ.get(
            "PYTORCH_NO_CUDA_MEMORY_CACHING", "not_set"
        ),
    }

    # Compute hash over the body (excluding the hash field itself)
    body_json = json.dumps(manifest, sort_keys=True)
    manifest["env_manifest_hash"] = hashlib.sha256(body_json.encode()).hexdigest()

    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture GPU environment manifest.")
    parser.add_argument("--out", default=None, help="Output JSON file path.")
    parser.add_argument("--device", type=int, default=0, help="CUDA device index.")
    args = parser.parse_args()

    manifest = capture_env(device=args.device)
    json_str = json.dumps(manifest, indent=2)

    if args.out:
        with open(args.out, "w") as f:
            f.write(json_str)
        print(f"[env_capture] Manifest written to: {args.out}")
    else:
        print(json_str)

    return 0


if __name__ == "__main__":
    sys.exit(main())
