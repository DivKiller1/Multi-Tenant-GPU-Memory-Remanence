"""
vllm_canary/run_canary.py — vLLM-based realistic workload canary test (Step 4)

Tests whether a probe can recover:
  1. Prompt text containing a unique canary string (UTF-8 scan)
  2. Token IDs of the canary (int32/int64 array scan)
  3. Fingerprints of model weight tensors (4 KiB chunk hash scan)

After vLLM processes a request and is killed, the probe allocates all free VRAM
and scans for the above signatures.

Usage:
    # Start vLLM in a separate terminal first, or use --auto-launch
    python vllm_canary/run_canary.py \\
        --model Qwen/Qwen2.5-3B-Instruct \\
        --host localhost --port 8000 \\
        --n-trials 10 \\
        --kill-mode clean  # or sigkill
        --backend cupy

Requirements:
    pip install vllm transformers requests cupy-cuda12x  (on CUDA 12.x)
    # or cupy-cuda11x for CUDA 11.x

NOTE: vLLM must be running on the same machine with the same GPU.
      The weight fingerprinting step loads the model weights with transformers
      BEFORE starting vLLM (or from the same cache directory).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import signal
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).parent.parent))
from env_capture import capture_env
from remlib.allocator import GPUAllocator, AllocatorBackend

BASE_DIR = Path(__file__).parent
RESULTS_DIR = BASE_DIR.parent / "results" / "raw"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Canary generation
# ---------------------------------------------------------------------------

def generate_canary() -> Tuple[str, str]:
    """
    Generate a unique canary string that is unlikely to appear in any model output.
    Returns (canary_tag, full_prompt).
    """
    nonce = secrets.token_hex(16)
    canary_tag = f"CANARY_REMANENCE_{nonce.upper()}"
    prompt = (
        f"Please repeat this code exactly once, verbatim: {canary_tag}. "
        f"Do not add any other text."
    )
    return canary_tag, prompt


def canary_to_utf8(canary_tag: str) -> bytes:
    return canary_tag.encode("utf-8")


def canary_to_token_arrays(canary_tag: str, tokenizer) -> List[bytes]:
    """
    Tokenize the canary and return its token IDs as int32 and int64 byte arrays.
    """
    tokens = tokenizer.encode(canary_tag, add_special_tokens=False)
    int32_bytes = struct.pack(f"<{len(tokens)}i", *tokens)
    int64_bytes = struct.pack(f"<{len(tokens)}q", *tokens)
    return [int32_bytes, int64_bytes]


# ---------------------------------------------------------------------------
# Weight fingerprinting
# ---------------------------------------------------------------------------

CHUNK_SIZE_4KiB = 4096


def fingerprint_weights(model_name_or_path: str) -> dict:
    """
    Load model weights with transformers and compute SHA-256 hashes of every
    4 KiB chunk of every tensor. Returns {chunk_hash_hex: (tensor_name, chunk_idx)}.
    
    This is run BEFORE vLLM starts, so the weights are already in the GPU
    memory when vLLM loads them. We fingerprint them from the CPU side.
    """
    print(f"[CANARY] Fingerprinting model weights: {model_name_or_path}")
    try:
        from transformers import AutoModelForCausalLM
        import torch
    except ImportError:
        print("[CANARY] transformers not available; skipping weight fingerprinting.")
        return {}

    # Load to CPU only (we just want the raw bytes for hashing)
    model = AutoModelForCausalLM.from_pretrained(
        model_name_or_path,
        torch_dtype=torch.float16,
        device_map="cpu",
        low_cpu_mem_usage=True,
    )

    fingerprints = {}
    for name, param in model.named_parameters():
        raw = param.detach().cpu().numpy().tobytes()
        for i in range(0, len(raw), CHUNK_SIZE_4KiB):
            chunk = raw[i : i + CHUNK_SIZE_4KiB]
            if len(chunk) < CHUNK_SIZE_4KiB:
                break  # skip partial last chunk
            h = hashlib.sha256(chunk).hexdigest()
            fingerprints[h] = (name, i // CHUNK_SIZE_4KiB)

    del model
    print(f"[CANARY] Fingerprinted {len(fingerprints)} 4KiB weight chunks.")
    return fingerprints


def scan_for_weight_chunks(raw: bytes, fingerprints: dict) -> Tuple[int, List[str]]:
    """
    Scan raw bytes for any 4 KiB chunk whose SHA-256 matches a known weight chunk.
    Returns (match_count, list_of_matched_tensor_names).
    """
    matches = 0
    matched_tensors = []
    for offset in range(0, len(raw) - CHUNK_SIZE_4KiB, CHUNK_SIZE_4KiB):
        chunk = raw[offset : offset + CHUNK_SIZE_4KiB]
        h = hashlib.sha256(chunk).hexdigest()
        if h in fingerprints:
            matches += 1
            matched_tensors.append(fingerprints[h][0])
    return matches, matched_tensors


# ---------------------------------------------------------------------------
# vLLM interaction
# ---------------------------------------------------------------------------

def send_prompt(
    canary_tag: str,
    prompt: str,
    host: str = "localhost",
    port: int = 8000,
    model: str = "Qwen/Qwen2.5-3B-Instruct",
) -> Optional[str]:
    """Send prompt to vLLM OpenAI-compatible API. Returns response text."""
    import requests  # type: ignore
    url = f"http://{host}:{port}/v1/completions"
    payload = {
        "model": model,
        "prompt": prompt,
        "max_tokens": 200,
        "temperature": 0.0,
    }
    try:
        resp = requests.post(url, json=payload, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["text"]
    except Exception as e:
        print(f"[CANARY] Request failed: {e}")
        return None


def launch_vllm(
    model: str,
    host: str = "localhost",
    port: int = 8000,
    extra_args: Optional[List[str]] = None,
) -> subprocess.Popen:
    """Launch vLLM server as a subprocess. Returns the Popen object."""
    cmd = [
        sys.executable, "-m", "vllm.entrypoints.openai.api_server",
        "--model", model,
        "--host", host,
        "--port", str(port),
        "--dtype", "float16",
        "--max-model-len", "4096",
    ]
    if extra_args:
        cmd.extend(extra_args)
    print(f"[CANARY] Launching vLLM: {' '.join(cmd)}")
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "PYTORCH_NO_CUDA_MEMORY_CACHING": "0"},
        # vLLM manages its own memory; do NOT disable caching for it
    )


def wait_for_vllm(host: str, port: int, timeout: int = 120) -> bool:
    """Wait until vLLM is ready. Returns True if ready within timeout."""
    import requests
    deadline = time.time() + timeout
    url = f"http://{host}:{port}/health"
    while time.time() < deadline:
        try:
            r = requests.get(url, timeout=2)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(2)
    return False


def kill_vllm(proc: subprocess.Popen, kill_mode: str) -> None:
    """Kill the vLLM process."""
    if kill_mode == "sigkill":
        proc.kill()
    else:
        proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


# ---------------------------------------------------------------------------
# Probe scan after vLLM death
# ---------------------------------------------------------------------------

def probe_scan(
    canary_utf8: bytes,
    token_arrays: List[bytes],
    fingerprints: dict,
    backend: AllocatorBackend,
    device: int,
) -> dict:
    """Allocate all free VRAM and scan for canary signatures."""
    print(f"[CANARY] Probing GPU memory for canary signatures...")
    free = GPUAllocator.free_vram_bytes(device)
    target = max(1024 * 1024, free - 64 * 1024 * 1024)

    alloc = None
    while target >= 1024 * 1024:
        try:
            alloc = GPUAllocator(backend=backend, size_bytes=target, device_id=device)
            break
        except Exception:
            target = int(target * 0.9)

    if alloc is None:
        return {"error": "could not allocate probe memory"}

    raw = alloc.read_back()
    alloc.free()
    print(f"[CANARY] Read back {len(raw) // 1024 // 1024} MiB from GPU.")

    # Scan for UTF-8 canary
    canary_found = raw.count(canary_utf8)
    canary_offsets = []
    pos = 0
    while True:
        idx = raw.find(canary_utf8, pos)
        if idx == -1:
            break
        canary_offsets.append(idx)
        pos = idx + 1
        if len(canary_offsets) >= 10:
            break

    # Scan for token ID arrays
    token_matches = {}
    for i, arr in enumerate(token_arrays):
        dtype = "int32" if i == 0 else "int64"
        count = raw.count(arr)
        token_matches[dtype] = count

    # Scan for weight chunk fingerprints
    weight_matches, matched_tensors = scan_for_weight_chunks(raw, fingerprints)
    matched_tensors_uniq = list(set(matched_tensors))[:20]  # cap output

    # Non-zero stats
    nonzero = sum(1 for b in raw if b != 0)

    return {
        "probe_size_bytes": len(raw),
        "canary_utf8_matches": canary_found,
        "canary_offsets_sample": canary_offsets[:10],
        "token_id_matches": token_matches,
        "weight_chunk_matches": weight_matches,
        "matched_tensors_sample": matched_tensors_uniq,
        "nonzero_bytes": nonzero,
        "nonzero_fraction": nonzero / len(raw) if raw else 0.0,
        "prompt_recovered": canary_found > 0,
        "response_recovered": False,  # response scanning not implemented; extend if needed
        "weights_recovered": weight_matches > 0,
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="vLLM canary remanence test.")
    parser.add_argument("--model", default="Qwen/Qwen2.5-3B-Instruct")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--n-trials", type=int, default=10)
    parser.add_argument("--kill-mode", choices=["clean", "sigkill"], default="clean")
    parser.add_argument("--backend", choices=["cupy", "torch", "auto"], default="auto")
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--auto-launch", action="store_true",
                        help="Launch vLLM automatically (requires vLLM installed).")
    parser.add_argument("--no-weight-fingerprint", action="store_true",
                        help="Skip weight fingerprinting (faster but less thorough).")
    args = parser.parse_args()

    if args.backend == "auto":
        try:
            import cupy  # noqa: F401
            backend = AllocatorBackend.CUPY
        except ImportError:
            backend = AllocatorBackend.TORCH
    elif args.backend == "cupy":
        backend = AllocatorBackend.CUPY
    else:
        backend = AllocatorBackend.TORCH

    env = capture_env(device=args.device)
    print(f"[CANARY] GPU: {env['gpu_name']} | Driver: {env['driver_version']}")

    # Weight fingerprinting (done once, before vLLM starts)
    fingerprints: dict = {}
    if not args.no_weight_fingerprint:
        try:
            fingerprints = fingerprint_weights(args.model)
        except Exception as e:
            print(f"[CANARY] Weight fingerprinting failed: {e}. Continuing without it.")

    # Tokenizer (for token ID arrays)
    tokenizer = None
    try:
        from transformers import AutoTokenizer
        tokenizer = AutoTokenizer.from_pretrained(args.model)
        print(f"[CANARY] Tokenizer loaded for {args.model}")
    except Exception as e:
        print(f"[CANARY] Tokenizer not available: {e}. Token ID scan disabled.")

    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    out_path = RESULTS_DIR / f"canary_{args.kill_mode}_{ts}.jsonl"
    print(f"[CANARY] Results: {out_path}")

    with open(out_path, "a") as out_f:
        for trial_i in range(args.n_trials):
            print(f"\n[CANARY] === Trial {trial_i + 1}/{args.n_trials} ===")

            canary_tag, prompt = generate_canary()
            canary_utf8 = canary_to_utf8(canary_tag)
            token_arrays = canary_to_token_arrays(canary_tag, tokenizer) if tokenizer else []
            print(f"[CANARY] Canary tag: {canary_tag[:30]}...")

            vllm_proc = None
            if args.auto_launch:
                vllm_proc = launch_vllm(args.model, args.host, args.port)
                print("[CANARY] Waiting for vLLM to be ready...")
                if not wait_for_vllm(args.host, args.port, timeout=180):
                    print("[CANARY] vLLM did not start in time. Skipping trial.")
                    if vllm_proc:
                        kill_vllm(vllm_proc, "sigkill")
                    continue

            # Send canary prompt
            response = send_prompt(canary_tag, prompt, args.host, args.port, args.model)
            print(f"[CANARY] Response: {str(response)[:100]}...")

            # Kill vLLM
            vllm_exit_ts = time.time()
            if vllm_proc:
                kill_vllm(vllm_proc, args.kill_mode)
                vllm_exit_ts = time.time()
                print(f"[CANARY] vLLM killed ({args.kill_mode}) at {vllm_exit_ts:.3f}")

            # Wait for GPU memory to be released
            time.sleep(1.0)

            # Probe scan
            probe_alloc_ts = time.time()
            scan = probe_scan(canary_utf8, token_arrays, fingerprints, backend, args.device)

            trial_result = {
                "trial_id": trial_i,
                "canary_tag": canary_tag,
                "prompt_length": len(prompt),
                "response": response,
                "kill_mode": args.kill_mode,
                "vllm_exit_ts": vllm_exit_ts,
                "probe_alloc_ts": probe_alloc_ts,
                "delay_s": probe_alloc_ts - vllm_exit_ts,
                "scan": scan,
                "env_manifest_hash": env["env_manifest_hash"],
            }

            print(f"[CANARY] prompt_recovered={scan.get('prompt_recovered')} "
                  f"weights_recovered={scan.get('weights_recovered')} "
                  f"weight_matches={scan.get('weight_chunk_matches')}")

            out_f.write(json.dumps(trial_result) + "\n")
            out_f.flush()

            # If auto-launched, vLLM is already dead. If external, keep going.

    print(f"\n[CANARY] Complete. Results: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
