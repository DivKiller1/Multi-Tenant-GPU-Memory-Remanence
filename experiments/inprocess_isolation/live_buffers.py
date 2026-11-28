"""
live_buffers.py — Does tenant A's data sit in memory that is still ALLOCATED after A's request?

See PREREGISTRATION_LIVE.md. After A's request, a probe walks torch.cuda.memory_snapshot(), copies every
`active_allocated` block that does not overlap a model parameter or buffer to the host (cudaMemcpy from the
raw address) and searches it for A's secret token IDs and for KV-cache chunks sampled from A's run.

    python live_buffers.py --mode dynamic      --condition none --n-trials 30
    python live_buffers.py --mode static_start --condition none --defense scrub
"""

from __future__ import annotations

import argparse
import ctypes
import json
import time

import numpy as np
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, StaticCache

from two_tenant_leak import (RESULTS, N_KV_CHUNKS, CHUNK, cache_tensors, chat_ids, count, new_secret,
                             sample_kv_chunks, secret_token_span)
from defenses import make_defense
from tenant_isolation import _load_cudart

PROMPT = "My bank account PIN is {s}. Remember it and confirm you saved it."
MAX_BLOCK = 512 << 20            # skip single blocks above 512 MiB (weights; nothing per-request is that big)


def weight_ranges(model) -> list[tuple[int, int]]:
    r = [(t.data_ptr(), t.data_ptr() + t.numel() * t.element_size())
         for t in list(model.parameters()) + list(model.buffers()) if t.is_cuda]
    return sorted(r)


def overlaps(a0: int, a1: int, ranges) -> bool:
    return any(a0 < r1 and r0 < a1 for r0, r1 in ranges)


def live_blocks(ranges) -> list[tuple[int, int]]:
    out = []
    for seg in torch.cuda.memory_snapshot():
        off = 0
        for blk in seg["blocks"]:
            size = int(blk["size"])
            addr = int(seg["address"]) + off
            off += size
            if blk["state"] == "active_allocated" and size <= MAX_BLOCK and not overlaps(addr, addr + size, ranges):
                out.append((addr, size))
    return out


def read_blocks(cudart, blocks) -> bytes:
    parts = []
    for addr, size in blocks:
        host = np.empty(size, dtype=np.uint8)
        rc = cudart.cudaMemcpy(host.ctypes.data_as(ctypes.c_void_p), ctypes.c_void_p(addr), ctypes.c_size_t(size), 2)
        if rc == 0:
            parts.append(host.tobytes())
    return b"".join(parts)


@torch.inference_mode()
def generate(model, ids, mask, cache=None):
    kw = {"past_key_values": cache, "disable_compile": True} if cache is not None else {}   # no Triton on Windows
    return model.generate(ids, attention_mask=mask, max_new_tokens=32, do_sample=False,
                          return_dict_in_generate=True, use_cache=True, **kw)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen2.5-0.5B-Instruct")
    ap.add_argument("--mode", choices=["dynamic", "static_start", "static_end"], required=True)
    ap.add_argument("--condition", choices=["none", "control"], default="none")
    ap.add_argument("--defense", default="none")
    ap.add_argument("--n-trials", type=int, default=30)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)
    defense = make_defense(a.defense)
    tok = AutoTokenizer.from_pretrained(a.model)
    model = AutoModelForCausalLM.from_pretrained(a.model, dtype=torch.float16).cuda().eval()
    cudart = _load_cudart()
    cudart.cudaMemcpy.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
    cudart.cudaMemcpy.restype = ctypes.c_int
    ranges = weight_ranges(model)
    cache = StaticCache(config=model.config, max_cache_len=256) if a.mode.startswith("static") else None

    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    tag = "" if a.defense == "none" else f"{a.defense}_"
    out = RESULTS / f"live_{tag}{a.mode}_{a.condition}_{ts}.jsonl"
    print(json.dumps({"gpu": torch.cuda.get_device_name(0), "mode": a.mode, "defense": a.defense}))
    with open(out, "w", encoding="utf-8") as f:
        for trial in range(a.n_trials):
            secret = new_secret()
            prompt, enc = chat_ids(tok, PROMPT.format(s=secret))
            span = secret_token_span(prompt, enc, secret)
            kv = []
            if a.condition != "control":
                with defense.tenant("a"):
                    if cache is not None and a.mode == "static_start":
                        with torch.inference_mode():
                            cache.reset()                        # the server's reset happens before A, not after
                    res = generate(model, enc["input_ids"].cuda(), enc["attention_mask"].cuda(), cache)
                    kv = sample_kv_chunks(cache_tensors(res.past_key_values), rng)
                    if cache is not None and a.mode == "static_end":
                        with torch.inference_mode():
                            cache.reset()                        # zero in place at the end of the request
                    del res
                defense.end_request("a")
            blocks = live_blocks(ranges)
            raw = read_blocks(cudart, blocks)
            id_pat = np.array(span, dtype="<i8").tobytes()
            rec = {"trial": trial, "mode": a.mode, "condition": a.condition, "defense": a.defense,
                   "live_blocks_scanned": len(blocks), "live_bytes_scanned": len(raw),
                   "secret_token_id_hits": count(raw, id_pat) if span else 0,
                   "kv_chunks_sampled": len(kv), "kv_chunks_found": sum(1 for c in kv if raw.find(c) != -1)}
            rec["tenant_data_found"] = bool(rec["secret_token_id_hits"] or rec["kv_chunks_found"])
            del raw
            defense.end_trial()
            f.write(json.dumps(rec) + "\n"); f.flush()
            print(f"[{a.mode}/{a.condition}/{a.defense} {trial + 1}/{a.n_trials}] found={rec['tenant_data_found']} "
                  f"kv={rec['kv_chunks_found']}/{rec['kv_chunks_sampled']} blocks={rec['live_blocks_scanned']} "
                  f"MiB={rec['live_bytes_scanned'] / 2**20:.1f}", flush=True)
    print("wrote", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
