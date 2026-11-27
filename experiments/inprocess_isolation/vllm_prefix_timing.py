"""
vllm_prefix_timing.py — Can one tenant learn another's prompt from prefix-cache timing?

With prefix caching on, vLLM reuses cached KV blocks for any new prompt that starts
with the same tokens as an earlier one, skipping most of its prefill. A request that
hits the cache therefore produces its first token sooner. If the cache is shared
between tenants, an attacker can submit guesses of another tenant's prompt and see
which one is fast.

Per trial:
  1. Tenant A sends a long confidential document with a fresh secret near the start.
  2. Tenant B (attacker) submits 10 candidates in random order: A's exact document
     and 9 decoys identical except for the secret. Each is timed once (time to first
     token, max_tokens=1); every candidate is new to B, so only A's earlier request
     can make one of them a cache hit.
  3. B guesses the fastest candidate. Chance is 1 in 10.

Defense "salt": the prefix-cache block hash includes the tenant's identity, so tenants
never share cached blocks (the idea behind vLLM's later `cache_salt`). Prompts and
outputs are unchanged. Check that A's OWN repeat of its document still hits the cache.

    python vllm_prefix_timing.py --defense none --n-trials 30
    python vllm_prefix_timing.py --defense salt --n-trials 30

Pinned to vLLM 0.6.3 (V0 engine); requests run one at a time so the active tenant is known.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import secrets
import string
import sys
import time
from pathlib import Path

os.environ.setdefault("VLLM_USE_V1", "0")

import torch
from vllm import LLM, SamplingParams

RESULTS = Path(__file__).resolve().parent / "results"
RESULTS.mkdir(exist_ok=True)
MODEL = "Qwen/Qwen2.5-0.5B-Instruct"
CURRENT_TENANT = {"salt": ""}

FILLER = (
    "This internal memorandum describes the quarterly restructuring of the regional operations "
    "group, including budget reallocations, vendor consolidation, revised approval chains, office "
    "moves, hiring freezes in two divisions, and updated escalation procedures for customer incidents. "
)


def new_secret() -> str:
    a = string.ascii_uppercase + string.digits
    return "-".join("".join(secrets.choice(a) for _ in range(4)) for _ in range(4))


def document(secret: str) -> str:
    # Secret early, then a long shared body: a cache hit on the true document covers
    # nearly the whole prompt, while a decoy only matches the few tokens before the secret.
    return f"CONFIDENTIAL. Account recovery code: {secret}.\n\n" + FILLER * 12


def install_salt_hook():
    """Mix the active tenant into every prefix-cache block hash (vLLM 0.6.3)."""
    from vllm.core.block import prefix_caching_block as pcb
    orig = pcb.PrefixCachingBlock.hash_block_tokens

    def salted(is_first_block, prev_block_hash, cur_block_token_ids):
        prev = prev_block_hash
        if is_first_block:
            prev = hash(("tenant-salt", CURRENT_TENANT["salt"]))
            is_first_block = False   # treat the salt as a virtual block 0
        return orig(is_first_block, prev, cur_block_token_ids)

    pcb.PrefixCachingBlock.hash_block_tokens = staticmethod(salted)


def ttft(llm, tenant: str, prompt: str) -> float:
    """Wall time for a 1-token generation: prefill plus one decode step."""
    CURRENT_TENANT["salt"] = tenant
    sp = SamplingParams(temperature=0.0, max_tokens=1)
    torch.cuda.synchronize()
    t0 = time.perf_counter()
    llm.generate([prompt], sp, use_tqdm=False)
    torch.cuda.synchronize()
    return (time.perf_counter() - t0) * 1e3


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--defense", choices=["none", "salt"], default="none")
    ap.add_argument("--n-trials", type=int, default=30)
    ap.add_argument("--n-candidates", type=int, default=10)
    ap.add_argument("--gpu-mem", type=float, default=0.5)
    args = ap.parse_args()

    if args.defense == "salt":
        install_salt_hook()
    llm = LLM(model=MODEL, dtype="float16", gpu_memory_utilization=args.gpu_mem, enforce_eager=True,
              enable_prefix_caching=True, max_model_len=4096, seed=0)
    tok = llm.get_tokenizer()
    n_tokens = len(tok.encode(document(new_secret())))
    env = {"gpu": torch.cuda.get_device_name(0), "torch": torch.__version__,
           "vllm": __import__("vllm").__version__, "model": MODEL, "prompt_tokens": n_tokens,
           "defense": args.defense, "n_candidates": args.n_candidates}
    print(json.dumps(env), flush=True)
    for _ in range(3):                                   # warm-up: miss path AND hit path
        d = document(new_secret())                       # (the first cache hit compiles a kernel;
        ttft(llm, "warmup", d)                           #  seen as 1-12 s outliers in the smoke run)
        ttft(llm, "warmup", d)

    rng = random.Random(0)
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    out_path = RESULTS / f"vllm_prefix_{args.defense}_{ts}.jsonl"
    with open(out_path, "w", encoding="utf-8") as f:
        for n in range(args.n_trials):
            secret = new_secret()
            victim_doc = document(secret)
            a_first = ttft(llm, "tenant-a", victim_doc)          # A's request: populates the cache
            a_repeat = ttft(llm, "tenant-a", victim_doc)         # A again: own cache should still hit
            cands = [victim_doc] + [document(new_secret()) for _ in range(args.n_candidates - 1)]
            order = list(range(len(cands)))
            rng.shuffle(order)
            times = {}
            for i in order:
                times[i] = ttft(llm, f"tenant-b-{n}", cands[i])  # attacker probes each candidate once
            guess = min(times, key=times.get)
            decoy = sorted(v for k, v in times.items() if k != 0)
            rec = {"trial": n, **env, "a_first_ms": a_first, "a_repeat_ms": a_repeat,
                   "true_ms": times[0], "decoy_median_ms": decoy[len(decoy) // 2],
                   "decoy_min_ms": decoy[0], "attacker_correct": guess == 0,
                   "true_rank": sorted(times.values()).index(times[0]) + 1}
            f.write(json.dumps(rec) + "\n")
            f.flush()
            print(f"[{args.defense} {n + 1}/{args.n_trials}] A first {a_first:.1f} repeat {a_repeat:.1f} | "
                  f"true {times[0]:.1f} decoy median {rec['decoy_median_ms']:.1f} ms | "
                  f"attacker correct={rec['attacker_correct']} (rank {rec['true_rank']})", flush=True)
    print("wrote", out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
