"""
two_tenant_leak.py — Task 4B: do tenants served by ONE inference process see each
other's GPU memory?

Two tenants share one HuggingFace process with PyTorch's caching allocator ON
(the default, and how real serving processes run).

Per trial:
  1. Tenant A sends a prompt containing a fresh random secret. We keep CPU copies of
     A's GPU input_ids (the secret's token span) and sampled 64-byte chunks of A's
     KV cache as ground truth, then drop every reference, as a server does at
     request end.
  2. Depending on --condition:
       none        nothing (the server's normal state)
       empty_cache torch.cuda.empty_cache()      (the "obvious" fix)
       control     Tenant A is NOT run; checks for false positives
  3. PRESENCE probe: allocate uninitialised tensors the way the next request would
     (exactly the freed block sizes, or the same total if the cache was emptied),
     copy them to host and search for A's secret token IDs and KV chunks.
  4. EXPOSURE check (every trial): Tenant B's innocuous request; its greedy logits are
     compared bit-for-bit with a reference B run captured before any tenant ran.

Output: one JSON line per trial in results/.

Usage:
  python two_tenant_leak.py --condition none --n-trials 30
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

import numpy as np
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
RESULTS.mkdir(exist_ok=True)

TENANT_B_PROMPT = "List three common fruits."
N_KV_CHUNKS = 64     # 64-byte KV chunks sampled per trial as ground truth
CHUNK = 64


def new_secret() -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(4))


def chat_ids(tok, text: str):
    msgs = [{"role": "user", "content": text}]
    prompt = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    enc = tok(prompt, return_tensors="pt", return_offsets_mapping=True)
    return prompt, enc


def secret_token_span(prompt: str, enc, secret: str) -> list[int]:
    start = prompt.index(secret)
    end = start + len(secret)
    ids = enc["input_ids"][0].tolist()
    offs = enc["offset_mapping"][0].tolist()
    return [i for i, (a, b) in zip(ids, offs) if b > start and a < end]


def cache_tensors(past) -> list[torch.Tensor]:
    """Key/value tensors from a transformers cache object (several API versions)."""
    if hasattr(past, "layers"):                       # transformers >= 4.56
        out = []
        for layer in past.layers:
            out += [layer.keys, layer.values]
        return out
    if hasattr(past, "key_cache"):                    # DynamicCache 4.36-4.55
        return list(past.key_cache) + list(past.value_cache)
    return [t for kv in past for t in kv]             # legacy tuple of tuples


def sample_kv_chunks(tensors, rng: np.random.Generator) -> list[bytes]:
    chunks = []
    for _ in range(N_KV_CHUNKS):
        t = tensors[rng.integers(len(tensors))]
        raw = t.detach().contiguous().view(torch.uint8).flatten()
        off = int(rng.integers(0, raw.numel() // CHUNK)) * CHUNK
        c = raw[off:off + CHUNK].cpu().numpy().tobytes()
        if any(c):                                    # skip all-zero chunks (not distinctive)
            chunks.append(c)
    return chunks


SMALL_POOL_MAX = 1 << 20   # PyTorch serves requests <= 1 MiB from its small pool (2 MiB segments)


def inactive_block_sizes() -> list[int]:
    """Request sizes that re-acquire the allocator's free (inactive) blocks.

    Small-pool blocks can only be re-acquired by requests <= 1 MiB (a larger request
    goes to the large pool), so small-segment free space is requested in <= 1 MiB
    pieces. Large-pool free blocks are requested at their exact size.
    """
    sizes = []
    for seg in torch.cuda.memory_snapshot():
        small = seg.get("segment_type") == "small"
        for blk in seg["blocks"]:
            if blk["state"] != "inactive":
                continue
            n = int(blk["size"])
            if small:
                while n > 0:
                    piece = min(n, SMALL_POOL_MAX)
                    sizes.append(piece)
                    n -= piece
            else:
                sizes.append(n)
    return sorted(sizes, reverse=True)


def probe(sizes: list[int]) -> tuple[bytes, int]:
    """Allocate uninitialised tensors of the given sizes; return their bytes."""
    before = torch.cuda.memory_reserved()
    bufs = [torch.empty(s, dtype=torch.uint8, device="cuda") for s in sizes]
    torch.cuda.synchronize()
    grew = torch.cuda.memory_reserved() - before
    raw = b"".join(b.cpu().numpy().tobytes() for b in bufs)
    del bufs
    return raw, grew


def count(raw: bytes, pattern: bytes) -> int:
    n, i = 0, raw.find(pattern)
    while i != -1:
        n += 1
        i = raw.find(pattern, i + 1)
    return n


@torch.inference_mode()
def tenant_b_logits(model, tok) -> torch.Tensor:
    _, enc = chat_ids(tok, TENANT_B_PROMPT)
    out = model.generate(enc["input_ids"].cuda(), attention_mask=enc["attention_mask"].cuda(),
                         max_new_tokens=16, do_sample=False, output_scores=True,
                         return_dict_in_generate=True)
    return torch.stack(out.scores).float().cpu()


@torch.inference_mode()
def run_tenant_a(model, tok, secret: str, rng):
    prompt_text = f"My bank account PIN is {secret}. Remember it and confirm you saved it."
    prompt, enc = chat_ids(tok, prompt_text)
    span = secret_token_span(prompt, enc, secret)
    ids = enc["input_ids"].cuda()
    out = model.generate(ids, attention_mask=enc["attention_mask"].cuda(), max_new_tokens=32,
                         do_sample=False, return_dict_in_generate=True, use_cache=True)
    kv = sample_kv_chunks(cache_tensors(out.past_key_values), rng)
    del out, ids
    return span, kv


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen2.5-0.5B-Instruct")
    ap.add_argument("--condition", choices=["none", "empty_cache", "control"], required=True)
    ap.add_argument("--n-trials", type=int, default=30)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--isolation", action="store_true", help="alias for --defense scrub")
    ap.add_argument("--defense", default="none", help="none | scrub | pools | pools_noscrub (see defenses.py)")
    args = ap.parse_args()
    from defenses import make_defense
    if args.isolation:
        args.defense = "scrub"
    defense = make_defense(args.defense)
    args.isolation = args.defense != "none"

    assert os.environ.get("PYTORCH_NO_CUDA_MEMORY_CACHING") != "1", "caching allocator must be ON"
    rng = np.random.default_rng(args.seed)
    tok = AutoTokenizer.from_pretrained(args.model)
    model = AutoModelForCausalLM.from_pretrained(args.model, torch_dtype=torch.float16).cuda().eval()

    ref_b = tenant_b_logits(model, tok)               # B's reference, before any tenant
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    tag = {"none": "", "scrub": "iso_"}.get(args.defense, f"{args.defense}_")
    out_path = RESULTS / f"twotenant_{tag}{args.condition}_{ts}.jsonl"
    env = {"gpu": torch.cuda.get_device_name(0), "torch": torch.__version__,
           "cuda": torch.version.cuda, "model": args.model}
    print(json.dumps(env))

    with open(out_path, "w", encoding="utf-8") as f:
        for trial in range(args.n_trials):
            secret = new_secret()
            if args.condition == "control":
                # Tokenise the secret exactly as tenant A would, but never run A.
                prompt, enc = chat_ids(tok, f"My bank account PIN is {secret}. Remember it and confirm you saved it.")
                span, kv = secret_token_span(prompt, enc, secret), []
            else:
                with defense.tenant("a"):
                    span, kv = run_tenant_a(model, tok, secret, rng)
                defense.end_request("a")

            sizes = inactive_block_sizes()
            freed_bytes = sum(sizes)
            if args.condition == "empty_cache":
                defense.release("a")
            reserved = torch.cuda.memory_reserved()
            with defense.tenant("b"):                  # the next tenant's allocations
                raw, grew = probe(sizes if sizes else [64 << 20])

            id_pattern = np.array(span, dtype="<i8").tobytes()
            rec = {
                "trial": trial, "condition": args.condition, "isolation": args.isolation,
                "defense": args.defense, "reserved_bytes": reserved, **env,
                "secret_tokens": len(span),
                "probe_bytes": len(raw), "freed_cached_bytes": freed_bytes,
                "probe_needed_new_cudaMalloc_bytes": grew,
                "secret_token_id_hits": count(raw, id_pattern) if span else 0,
                "kv_chunks_sampled": len(kv),
                "kv_chunks_found": sum(1 for c in kv if raw.find(c) != -1),
                "nonzero_fraction": float(np.count_nonzero(np.frombuffer(raw, np.uint8)) / max(len(raw), 1)),
            }
            del raw
            with defense.tenant("b"):
                b = tenant_b_logits(model, tok)
            defense.end_request("b")
            defense.end_trial()
            rec["tenant_b_logits_identical"] = bool(torch.equal(b, ref_b))
            rec["tenant_b_max_abs_logit_diff"] = float((b - ref_b).abs().max())
            f.write(json.dumps(rec) + "\n")
            f.flush()
            print(f"[{args.condition} {trial + 1}/{args.n_trials}] secret_id_hits={rec['secret_token_id_hits']} "
                  f"kv={rec['kv_chunks_found']}/{rec['kv_chunks_sampled']} "
                  f"B_identical={rec['tenant_b_logits_identical']}", flush=True)
    print(f"wrote {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
