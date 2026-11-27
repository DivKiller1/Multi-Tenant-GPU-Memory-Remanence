"""
bench_pools.py — Memory and latency cost: scrub-on-switch vs per-tenant memory pools.

N tenants (1..6) each send one request, in turn, to the same model. For each
defense we record GPU memory reserved after each tenant and per-request time.

  scrub : one shared cache, freed blocks zeroed at request end (TenantIsolation)
  pools : one torch.cuda.MemPool per tenant, kept alive (no sharing of freed memory)

    python bench_pools.py           # writes results/bench_pools_<ts>.json
"""

from __future__ import annotations

import gc
import json
import statistics
import time

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

from defenses import make_defense
from two_tenant_leak import RESULTS, chat_ids

MiB = 1 << 20
N_TENANTS = 6
REPEATS = 3


def one_request(model, tok, text, n_tokens=32):
    _, enc = chat_ids(tok, text)
    with torch.inference_mode():
        out = model.generate(enc["input_ids"].cuda(), attention_mask=enc["attention_mask"].cuda(),
                             max_new_tokens=n_tokens, min_new_tokens=n_tokens, do_sample=False)
    del out


def main():
    tok = AutoTokenizer.from_pretrained("Qwen/Qwen2.5-0.5B-Instruct")
    model = AutoModelForCausalLM.from_pretrained("Qwen/Qwen2.5-0.5B-Instruct", dtype=torch.float16).cuda().eval()
    one_request(model, tok, "warm up", 4)
    report = {"gpu": torch.cuda.get_device_name(0), "torch": torch.__version__, "runs": []}

    for rep in range(REPEATS):
        for name in ("scrub", "pools"):
            gc.collect()
            torch.cuda.empty_cache()
            d = make_defense(name)
            if name == "scrub":
                d.iso.scrub("warm-up")
            base = torch.cuda.memory_reserved()
            reserved, times = [], []
            for i in range(N_TENANTS):
                t = f"tenant-{i}"
                torch.cuda.synchronize()
                t0 = time.perf_counter()
                with d.tenant(t):
                    one_request(model, tok, f"Tenant {i}: write two sentences about the sea.")
                d.end_request(t)
                torch.cuda.synchronize()
                times.append((time.perf_counter() - t0) * 1e3)
                reserved.append((torch.cuda.memory_reserved() - base) / MiB)
            run = {"rep": rep, "defense": name, "reserved_mib_after_each_tenant": reserved,
                   "request_ms": times, "mean_request_ms": statistics.mean(times)}
            report["runs"].append(run)
            print(name, rep, "reserved MiB:", [round(x) for x in reserved],
                  "mean ms:", round(run["mean_request_ms"]), flush=True)
            if name == "pools":
                for i in range(N_TENANTS):
                    d.pools.release(f"tenant-{i}")
            del d

    path = RESULTS / f"bench_pools_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.json"
    path.write_text(json.dumps(report, indent=1))
    print("wrote", path)


if __name__ == "__main__":
    main()
