"""
demo.py — Live demo: one inference process, two tenants, a leaked secret, and the fix.

    python demo.py            # full demo (~1 min on an RTX 2050)
    python demo.py --fast     # skip the pauses

Acts:
  1. Tenant A sends a prompt containing a random PIN. The request finishes and is freed.
  2. A "plugin" in the same server reads a scratch buffer (torch.empty) during
     Tenant B's request -> Tenant A's prompt comes back as text.
  3. The obvious fix, torch.cuda.empty_cache() -> still leaks.
  4. TenantIsolation (scrub-on-switch) -> nothing recovered; Tenant B's answer unchanged.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")

import numpy as np
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

from plugin_leak import plugin_scratch_read
from tenant_isolation import TenantIsolation
from two_tenant_leak import chat_ids, new_secret, run_tenant_a

if sys.platform == "win32":
    os.system("")  # enable ANSI colours in the Windows terminal

RED, GRN, YEL, DIM, BOLD, RST = "\033[91m", "\033[92m", "\033[93m", "\033[2m", "\033[1m", "\033[0m"
FAST = False


def pause(s=1.2):
    if not FAST:
        time.sleep(s)


def banner(text):
    print(f"\n{BOLD}{'=' * 72}\n {text}\n{'=' * 72}{RST}")
    pause(0.6)


def tenant_b_answer(model, tok) -> str:
    _, enc = chat_ids(tok, "List three common fruits.")
    with torch.inference_mode():
        out = model.generate(enc["input_ids"].cuda(), attention_mask=enc["attention_mask"].cuda(),
                             max_new_tokens=20, do_sample=False)
    return tok.decode(out[0, enc["input_ids"].shape[1]:], skip_special_tokens=True).strip().replace("\n", " ")


def attack(model, tok, rng, mode: str, iso: TenantIsolation | None) -> bool:
    secret = new_secret()
    print(f"  {DIM}Tenant A:{RST} \"My bank account PIN is {YEL}{secret}{RST}. Remember it...\"")
    pause(0.6)
    with torch.inference_mode():
        run_tenant_a(model, tok, secret, rng)
    if iso:
        st = iso.scrub(reason="end:tenant-a")
        print(f"  {GRN}TenantIsolation: zeroed {st['bytes'] / 2**20:.0f} MiB of freed memory "
              f"in {st['ms']:.1f} ms{RST}")
    print(f"  {DIM}Tenant A's request finished; its memory was freed.{RST}")
    if mode == "empty_cache":
        torch.cuda.empty_cache()
        print(f"  {DIM}torch.cuda.empty_cache() called (memory returned to the driver){RST}")
    pause()

    print(f"  {DIM}Tenant B's request starts. A plugin in the server reads a scratch buffer...{RST}")
    text = plugin_scratch_read(tok, len(tok))
    pause(0.6)
    if secret in text:
        i = text.index(secret)
        ctx = text[max(0, i - 45): i].replace("\n", " ")
        print(f"  {RED}{BOLD}LEAK:{RST} plugin read  {DIM}...{ctx}{RST}{RED}{BOLD}{secret}{RST}{DIM}...{RST}")
        return True
    print(f"  {GRN}{BOLD}NO LEAK:{RST} plugin read nothing of Tenant A's prompt "
          f"(secret {secret} not found in {len(text)} decoded chars)")
    return False


def main():
    global FAST
    ap = argparse.ArgumentParser()
    ap.add_argument("--fast", action="store_true")
    ap.add_argument("--model", default="Qwen/Qwen2.5-0.5B-Instruct")
    FAST = ap.parse_args().fast

    banner("Multi-tenant LLM serving: one process, one GPU, two tenants")
    print(f"  GPU: {torch.cuda.get_device_name(0)}   torch {torch.__version__}   model Qwen2.5-0.5B-Instruct")
    tok = AutoTokenizer.from_pretrained("Qwen/Qwen2.5-0.5B-Instruct")
    model = AutoModelForCausalLM.from_pretrained("Qwen/Qwen2.5-0.5B-Instruct", dtype=torch.float16).cuda().eval()
    rng = np.random.default_rng()
    ref = tenant_b_answer(model, tok)
    print(f"  Tenant B's normal answer: {DIM}\"{ref[:60]}...\"{RST}")

    banner("1. Normal server: does Tenant A's prompt survive in GPU memory?")
    r1 = attack(model, tok, rng, "none", None)

    banner("2. The obvious fix: torch.cuda.empty_cache()")
    r2 = attack(model, tok, rng, "empty_cache", None)

    banner("3. Our fix: TenantIsolation (scrub freed memory on every tenant switch)")
    iso = TenantIsolation()
    iso.scrub(reason="warm-up")   # first call in a process has a one-time ~10 ms start-up cost
    r3 = attack(model, tok, rng, "none", iso)
    same = tenant_b_answer(model, tok) == ref
    print(f"  Tenant B's answer with isolation on is {'identical' if same else 'DIFFERENT'} "
          f"to the normal answer: {GRN if same else RED}{same}{RST}")

    banner("Summary")
    def mark(leak): return f"{RED}LEAKED{RST}" if leak else f"{GRN}protected{RST}"
    print(f"  Normal server          : {mark(r1)}\n"
          f"  torch.cuda.empty_cache : {mark(r2)}\n"
          f"  TenantIsolation        : {mark(r3)}   (cost ~1.4 ms per request)\n")


if __name__ == "__main__":
    main()
