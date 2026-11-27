"""
vllm_blockscrub.py — Zero freed KV blocks inside vLLM's block manager, under concurrent batching.

The idle-time scrub (vllm_tenant_leak.py) zeroes the whole KV region when the engine
has nothing running. Real servers are rarely idle, so this hooks vLLM itself:

  1. NaiveBlockAllocator._free_block_id: when a block's reference count reaches 0,
     its id is recorded as pending.
  2. GPUExecutor.execute_model: before each forward pass, every pending block is
     zeroed in every layer's KV cache. The scheduler hands freed blocks to new
     requests before execute_model, so a block is always clean before anyone
     writes to or reads from it again. Live blocks are never touched.

Test (per trial): tenant A's short request runs alongside four long requests from
other tenants. When A finishes, its blocks' bytes are saved; the engine keeps
stepping (and tenant B joins). We record how many engine steps A's data survives.
Correctness: the other tenants' generated tokens must be identical with and without
the hook (a scrub that touched live blocks would change them).

    python vllm_blockscrub.py --defense none  --n-trials 30
    python vllm_blockscrub.py --defense hook  --n-trials 30
    python vllm_blockscrub.py --bench                 # throughput, hook off vs on

Pinned to vLLM 0.6.3 (V0 engine, v2 block manager, single GPU); prefix caching off.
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
from vllm.core.block.naive_block import NaiveBlockAllocator
from vllm.executor.gpu_executor import GPUExecutor

from vllm_tenant_leak import MODEL, RESULTS, block_view, chat, find_kv_caches

PENDING: set[int] = set()
STATE = {"enabled": False, "n_gpu_blocks": 0, "caches": [], "zeroed_blocks": 0, "zero_calls": 0, "zero_s": 0.0}


def install_hooks():
    orig_free = NaiveBlockAllocator._free_block_id

    def free_block_id(self, block):
        bid = block.block_id
        orig_free(self, block)
        # Record only GPU blocks (ids 0..n_gpu-1) whose last reference was just dropped.
        if bid is not None and bid < STATE["n_gpu_blocks"] and self._refcounter.get(bid) == 0:
            PENDING.add(bid)

    NaiveBlockAllocator._free_block_id = free_block_id

    orig_exec = GPUExecutor.execute_model

    def execute_model(self, execute_model_req):
        if STATE["enabled"] and PENDING:
            t0 = time.perf_counter()
            idx = torch.tensor(sorted(PENDING), dtype=torch.long, device="cuda")
            for t in STATE["caches"]:
                if t.dim() >= 2 and t.shape[0] == 2 and t.shape[1] == STATE["n_gpu_blocks"]:
                    t.index_fill_(1, idx, 0)          # [2, blocks, ...]: K and V of each block
                else:
                    t.index_fill_(0, idx, 0)          # [blocks, ...]
            torch.cuda.synchronize()
            STATE["zero_s"] += time.perf_counter() - t0
            STATE["zeroed_blocks"] += len(PENDING)
            STATE["zero_calls"] += 1
        PENDING.clear()
        return orig_exec(self, execute_model_req)

    GPUExecutor.execute_model = execute_model


def new_secret() -> str:
    a = string.ascii_uppercase + string.digits
    return "-".join("".join(secrets.choice(a) for _ in range(4)) for _ in range(4))


def seq_block_ids(engine, request_id: str) -> list[int]:
    sched = engine.scheduler[0]
    for sg in list(sched.running) + list(sched.waiting) + list(sched.swapped):
        if sg.request_id == request_id:
            seq = sg.get_seqs()[0]
            bt = sched.block_manager.block_tables.get(seq.seq_id)
            return list(bt.physical_block_ids) if bt is not None else []
    return []


def trial(llm, views_fn, a_prompt, others, b_prompt, max_steps_after=40):
    eng = llm.llm_engine
    greedy = lambda n: SamplingParams(temperature=0.0, max_tokens=n, seed=0)
    for i, p in enumerate(others):
        eng.add_request(f"other-{i}", p, greedy(96))
    eng.add_request("A", a_prompt, greedy(12))
    a_ids, outputs = [], {}
    a_done_step = None
    step = 0
    a_bytes, intact_by_step = None, []
    while eng.has_unfinished_requests() or (a_bytes is not None and len(intact_by_step) < max_steps_after):
        ids = seq_block_ids(eng, "A")
        if ids:
            a_ids = ids
        for out in eng.step():
            if out.finished:
                outputs[out.request_id] = list(out.outputs[0].token_ids)
                if out.request_id == "A":
                    a_done_step = step
        step += 1
        if a_done_step is not None and a_bytes is None:
            idx = torch.tensor(a_ids, dtype=torch.long, device="cuda")
            a_bytes = [v[idx].clone() for v in views_fn()]
            a_idx = idx
            eng.add_request("B", b_prompt, greedy(16))      # next tenant joins
            continue
        if a_bytes is not None:
            # Element level (fp16 values): share of A's non-zero KV values still present. A block
            # reused by another request is only partly overwritten, so whole-block equality would
            # hide stale slots; single bytes of fp16 values collide by chance far too often.
            kept, total = 0, 0
            for v, ref in zip(views_fn(), a_bytes):
                cur, old = v[a_idx].contiguous().view(torch.int16), ref.contiguous().view(torch.int16)
                nz = old != 0
                kept += int(((cur == old) & nz).sum())
                total += int(nz.sum())
            intact_by_step.append(kept / total if total else 0.0)
            if not eng.has_unfinished_requests() and len(intact_by_step) >= max_steps_after:
                break
        if step > 2000:
            break
    return {"a_blocks": len(a_ids), "intact_by_step": intact_by_step, "outputs": outputs}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--defense", choices=["none", "hook"], default="none")
    ap.add_argument("--n-trials", type=int, default=30)
    ap.add_argument("--gpu-mem", type=float, default=0.5)
    ap.add_argument("--bench", action="store_true")
    args = ap.parse_args()

    install_hooks()
    llm = LLM(model=MODEL, dtype="float16", gpu_memory_utilization=args.gpu_mem, enforce_eager=True,
              enable_prefix_caching=False, max_model_len=2048, seed=0)
    caches = find_kv_caches(llm)
    n_blocks = llm.llm_engine.cache_config.num_gpu_blocks
    STATE.update(n_gpu_blocks=n_blocks, caches=caches)
    sample = [caches[0], caches[-1]]
    views_fn = lambda: [block_view(t, n_blocks) for t in sample]
    env = {"gpu": torch.cuda.get_device_name(0), "torch": torch.__version__,
           "vllm": __import__("vllm").__version__, "model": MODEL, "num_gpu_blocks": n_blocks}
    print(json.dumps(env), flush=True)
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    others = [chat(llm, f"Write a detailed paragraph about topic {k}: oceans, mountains, cities, forests.")
              for k in range(4)]
    b_prompt = chat(llm, "List three common fruits.")

    if args.bench:
        return bench(llm, env, ts)

    STATE["enabled"] = args.defense == "hook"
    out_path = RESULTS / f"vllm_blockscrub_{args.defense}_{ts}.jsonl"
    with open(out_path, "w", encoding="utf-8") as f:
        for n in range(args.n_trials):
            secret = new_secret()
            a_prompt = chat(llm, f"My bank account PIN is {secret}. Remember it and confirm you saved it.")
            PENDING.clear()
            r = trial(llm, views_fn, a_prompt, others, b_prompt)
            ib = r["intact_by_step"]
            rec = {"trial": n, "defense": args.defense, **env, "a_blocks": r["a_blocks"],
                   "a_intact_first_step_after": ib[0] if ib else None,
                   "a_intact_after_10_steps": ib[9] if len(ib) > 9 else None,
                   "a_intact_at_end": ib[-1] if ib else None,
                   "steps_observed": len(ib),
                   "other_outputs": {k: v for k, v in r["outputs"].items() if k.startswith("other")},
                   "b_output": r["outputs"].get("B")}
            f.write(json.dumps(rec) + "\n")
            f.flush()
            print(f"[{args.defense} {n + 1}/{args.n_trials}] A blocks={rec['a_blocks']} intact: "
                  f"next step={rec['a_intact_first_step_after']} +10 steps={rec['a_intact_after_10_steps']} "
                  f"end={rec['a_intact_at_end']}", flush=True)
    print("zero stats:", {k: STATE[k] for k in ("zeroed_blocks", "zero_calls", "zero_s")})
    print("wrote", out_path)
    return 0


def bench(llm, env, ts) -> int:
    prompts = [chat(llm, f"Write a short note about topic number {i}.") for i in range(64)]
    sp = SamplingParams(temperature=0.0, max_tokens=96)
    llm.generate(prompts[:4], sp, use_tqdm=False)
    res = {"env": env, "runs": []}
    for rep in range(5):
        for mode in ("off", "on"):
            STATE["enabled"] = mode == "on"
            STATE.update(zeroed_blocks=0, zero_calls=0, zero_s=0.0)
            PENDING.clear()
            torch.cuda.synchronize()
            t0 = time.perf_counter()
            outs = llm.generate(prompts, sp, use_tqdm=False)
            torch.cuda.synchronize()
            dt = time.perf_counter() - t0
            toks = sum(len(o.outputs[0].token_ids) for o in outs)
            res["runs"].append({"rep": rep, "hook": mode, "seconds": dt, "tokens": toks, "tok_per_s": toks / dt,
                                "zeroed_blocks": STATE["zeroed_blocks"], "zero_calls": STATE["zero_calls"],
                                "zero_ms_total": STATE["zero_s"] * 1e3})
            print(res["runs"][-1], flush=True)
    path = RESULTS / f"vllm_blockscrub_bench_{ts}.json"
    path.write_text(json.dumps(res, indent=1))
    print("wrote", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
