"""
bench_scrub.py — Cost of TenantIsolation.scrub().

Part 1 (synthetic): free N MiB of tensors (N = 16 .. 1536), time scrub; 10 repeats each.
Part 2 (realistic): scrub at the end of real Qwen2.5-0.5B requests with growing
generation length (32 .. 512 new tokens); also time the request itself.

Output: results/bench_scrub_<ts>.json
"""

from __future__ import annotations

import json
import statistics
import time

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

from tenant_isolation import TenantIsolation
from two_tenant_leak import RESULTS, chat_ids

MiB = 1 << 20


def ms_stats(xs):
    return {"mean_ms": statistics.mean(xs), "sd_ms": statistics.stdev(xs) if len(xs) > 1 else 0.0,
            "min_ms": min(xs), "max_ms": max(xs)}


def main():
    iso = TenantIsolation(patch_empty_cache=False)
    report = {"gpu": torch.cuda.get_device_name(0), "torch": torch.__version__, "synthetic": [], "requests": []}

    for mib in [16, 64, 256, 512, 1024, 1536]:
        times, freed = [], []
        for _ in range(10):
            ts = [torch.empty(4 * MiB, dtype=torch.uint8, device="cuda") for _ in range(mib // 4)]
            del ts
            st = iso.scrub()
            times.append(st["ms"]); freed.append(st["bytes"])
        report["synthetic"].append({"freed_mib_target": mib, "scrubbed_mib": statistics.mean(freed) / MiB,
                                    **ms_stats(times), "gb_per_s": (statistics.mean(freed) / 1e9) / (statistics.mean(times) / 1e3)})
        print(report["synthetic"][-1], flush=True)
        torch.cuda.empty_cache()

    tok = AutoTokenizer.from_pretrained("Qwen/Qwen2.5-0.5B-Instruct")
    model = AutoModelForCausalLM.from_pretrained("Qwen/Qwen2.5-0.5B-Instruct", dtype=torch.float16).cuda().eval()
    _, enc = chat_ids(tok, "Write a detailed story about a lighthouse keeper.")
    ids, mask = enc["input_ids"].cuda(), enc["attention_mask"].cuda()
    with torch.inference_mode():
        model.generate(ids, attention_mask=mask, max_new_tokens=8, do_sample=False)   # warm-up
        for n in [32, 128, 512]:
            req, scr, freed = [], [], []
            for _ in range(5):
                torch.cuda.synchronize(); t0 = time.perf_counter()
                out = model.generate(ids, attention_mask=mask, max_new_tokens=n, min_new_tokens=n, do_sample=False)
                torch.cuda.synchronize(); req.append((time.perf_counter() - t0) * 1e3)
                del out
                st = iso.scrub(); scr.append(st["ms"]); freed.append(st["bytes"])
            r = {"new_tokens": n, "request": ms_stats(req), "scrub": ms_stats(scr),
                 "scrubbed_mib": statistics.mean(freed) / MiB,
                 "overhead_pct": 100 * statistics.mean(scr) / statistics.mean(req)}
            report["requests"].append(r)
            print(r, flush=True)

    path = RESULTS / f"bench_scrub_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.json"
    path.write_text(json.dumps(report, indent=2))
    print("wrote", path)


if __name__ == "__main__":
    main()
