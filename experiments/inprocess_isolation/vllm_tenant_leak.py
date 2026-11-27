"""
vllm_tenant_leak.py — Does tenant data persist in vLLM's paged KV cache across requests?

vLLM pre-allocates one KV-cache region at start-up and hands fixed-size blocks to
requests. A finished request's blocks go back to the free list without being
cleared. So the question differs from the PyTorch-allocator test: not "does
torch.empty return stale memory" (vLLM's KV memory never goes through it) but
"do tenant A's KV blocks keep A's data after A finishes, and after B runs?"

Per trial:
  1. Per-block signatures of the KV cache (first and last layer) before A.
  2. Tenant A's request (prompt with a fresh secret). Blocks whose signature
     changed are A's blocks; their exact bytes are copied to host.
  3. --defense scrub: zero every free KV block (engine idle -> all blocks free).
  4. Tenant B's request (fixed prompt). Its greedy tokens and logprobs are
     compared with a reference taken before any tenant ran.
  5. Presence = share of A's blocks still byte-identical after A ended, and after B.

    python vllm_tenant_leak.py --defense none  --n-trials 30
    python vllm_tenant_leak.py --defense scrub --n-trials 30
    python vllm_tenant_leak.py --bench               # scrub cost and batch throughput

Pinned to vLLM 0.6.3 (V0 engine, single GPU, in-process worker); prefix caching off.
"""

from __future__ import annotations

import argparse
import json
import os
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
TENANT_B_PROMPT = "List three common fruits."


def new_secret() -> str:
    a = string.ascii_uppercase + string.digits
    return "-".join("".join(secrets.choice(a) for _ in range(4)) for _ in range(4))


def find_kv_caches(llm) -> list[torch.Tensor]:
    """Locate the per-layer KV-cache tensors of the (single) in-process worker."""
    w = llm.llm_engine.model_executor.driver_worker
    w = getattr(w, "worker", w)                       # WorkerWrapperBase in some versions
    for attr in ("gpu_cache", "kv_cache"):
        c = getattr(w, attr, None)
        if c:
            caches = c[0] if isinstance(c[0], (list, tuple)) else c   # [virtual_engine][layer]
            return [t for t in caches if isinstance(t, torch.Tensor) and t.is_cuda]
    raise RuntimeError("could not find KV cache tensors on the worker")


def block_view(t: torch.Tensor, n_blocks: int) -> torch.Tensor:
    """View one layer's cache as [n_blocks, bytes_per_block] (K and V of a block together)."""
    u8 = t.view(torch.uint8)
    if u8.shape[0] == 2 and u8.shape[1] == n_blocks:           # [2, blocks, ...]
        return u8.reshape(2, n_blocks, -1).permute(1, 0, 2).reshape(n_blocks, -1)
    return u8.reshape(n_blocks, -1)


def signatures(views: list[torch.Tensor]) -> torch.Tensor:
    """Cheap per-block signature over the sampled layers (int64 sums of bytes)."""
    return torch.stack([v.to(torch.int64).sum(dim=1) for v in views]).sum(dim=0)


def chat(llm, text: str) -> str:
    tok = llm.get_tokenizer()
    return tok.apply_chat_template([{"role": "user", "content": text}], tokenize=False, add_generation_prompt=True)


def run(llm, prompt: str, max_tokens: int, logprobs: int | None = None):
    sp = SamplingParams(temperature=0.0, max_tokens=max_tokens, logprobs=logprobs, seed=0)
    out = llm.generate([prompt], sp, use_tqdm=False)[0].outputs[0]
    return out


def b_fingerprint(out) -> list:
    """Greedy token ids plus each step's top logprobs, for bit-for-bit comparison."""
    fp = [list(out.token_ids)]
    for step in out.logprobs or []:
        fp.append(sorted((int(k), float(v.logprob)) for k, v in step.items()))
    return fp


def scrub(caches: list[torch.Tensor]) -> float:
    """Zero every KV block. Valid as 'zero all free blocks' because the engine is idle here."""
    torch.cuda.synchronize()
    t0 = time.perf_counter()
    for t in caches:
        t.zero_()
    torch.cuda.synchronize()
    return (time.perf_counter() - t0) * 1e3


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--defense", choices=["none", "scrub"], default="none")
    ap.add_argument("--n-trials", type=int, default=30)
    ap.add_argument("--gpu-mem", type=float, default=0.5)
    ap.add_argument("--bench", action="store_true", help="measure scrub cost and batch throughput instead")
    args = ap.parse_args()

    llm = LLM(model=MODEL, dtype="float16", gpu_memory_utilization=args.gpu_mem, enforce_eager=True,
              enable_prefix_caching=False, max_model_len=2048, seed=0)
    caches = find_kv_caches(llm)
    n_blocks = llm.llm_engine.cache_config.num_gpu_blocks
    sample = [caches[0], caches[-1]]

    def views():
        # Rebuilt on every use: block_view may copy (permute+reshape), so a stored view goes stale.
        return [block_view(t, n_blocks) for t in sample]
    env = {"gpu": torch.cuda.get_device_name(0), "torch": torch.__version__,
           "vllm": __import__("vllm").__version__, "model": MODEL, "num_gpu_blocks": n_blocks,
           "block_size": llm.llm_engine.cache_config.block_size, "layers": len(caches),
           "kv_cache_bytes": sum(t.numel() * t.element_size() for t in caches)}
    print(json.dumps(env), flush=True)
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())

    if args.bench:
        return bench(llm, caches, env, ts)

    b_prompt = chat(llm, TENANT_B_PROMPT)
    ref = b_fingerprint(run(llm, b_prompt, 16, logprobs=5))
    out_path = RESULTS / f"vllm_{args.defense}_{ts}.jsonl"
    with open(out_path, "w", encoding="utf-8") as f:
        for trial in range(args.n_trials):
            secret = new_secret()
            sig0 = signatures(views())
            run(llm, chat(llm, f"My bank account PIN is {secret}. Remember it and confirm you saved it."), 32)
            torch.cuda.synchronize()
            sig1 = signatures(views())
            a_blocks = torch.nonzero(sig1 != sig0).flatten()
            a_bytes = [v[a_blocks].clone() for v in views()]        # A's KV, on GPU (small)

            def still_a() -> float:
                if a_blocks.numel() == 0:
                    return 0.0
                same = torch.ones(a_blocks.numel(), dtype=torch.bool, device=a_blocks.device)
                for v, ref_bytes in zip(views(), a_bytes):
                    same &= (v[a_blocks] == ref_bytes).all(dim=1)
                return float(same.float().mean())

            present_after_a = still_a()
            scrub_ms = scrub(caches) if args.defense == "scrub" else 0.0
            present_after_scrub = still_a()
            b = b_fingerprint(run(llm, b_prompt, 16, logprobs=5))
            present_after_b = still_a()
            rec = {"trial": trial, "defense": args.defense, **env,
                   "a_blocks": int(a_blocks.numel()),
                   "a_present_after_request": present_after_a,
                   "a_present_after_scrub": present_after_scrub,
                   "a_present_after_b": present_after_b,
                   "scrub_ms": scrub_ms,
                   "b_output_identical": b == ref}
            f.write(json.dumps(rec) + "\n")
            f.flush()
            print(f"[{args.defense} {trial + 1}/{args.n_trials}] A blocks={rec['a_blocks']} "
                  f"present: after A={present_after_a:.2f} after scrub={present_after_scrub:.2f} "
                  f"after B={present_after_b:.2f}  B identical={rec['b_output_identical']}", flush=True)
    print("wrote", out_path)
    return 0


def bench(llm, caches, env, ts) -> int:
    """Scrub cost (full KV region) and batched throughput with/without a scrub per batch."""
    scrubs = [scrub(caches) for _ in range(20)]
    prompts = [chat(llm, f"Write a short note about topic number {i}.") for i in range(32)]
    sp = SamplingParams(temperature=0.0, max_tokens=64)
    llm.generate(prompts[:4], sp, use_tqdm=False)                 # warm-up
    res = {"env": env, "scrub_full_kv_ms": scrubs, "runs": []}
    for rep in range(3):
        for mode in ("off", "on"):
            torch.cuda.synchronize()
            t0 = time.perf_counter()
            outs = llm.generate(prompts, sp, use_tqdm=False)
            if mode == "on":
                scrub(caches)
            torch.cuda.synchronize()
            dt = time.perf_counter() - t0
            toks = sum(len(o.outputs[0].token_ids) for o in outs)
            res["runs"].append({"rep": rep, "scrub": mode, "seconds": dt, "tokens": toks, "tok_per_s": toks / dt})
            print(res["runs"][-1], flush=True)
    path = RESULTS / f"vllm_bench_{ts}.json"
    path.write_text(json.dumps(res, indent=1))
    print("wrote", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
