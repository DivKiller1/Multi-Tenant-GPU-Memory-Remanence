"""
server.py — Minimal multi-tenant LLM inference server (one process, one GPU).

All tenants share one model and one CUDA context, like a typical shared serving
process. Requests are served one at a time (a GPU lock), as a small single-GPU
server would.

    ISOLATION=1 uvicorn server:app --port 8000     # scrub-on-switch enabled
    ISOLATION=0 uvicorn server:app --port 8000     # baseline

POST /generate  {"tenant": "a", "prompt": "...", "max_new_tokens": 16}
GET  /stats     scrub statistics (count, mean ms, bytes)
"""

from __future__ import annotations

import os
import statistics
import threading
import time

import torch
from fastapi import FastAPI
from pydantic import BaseModel
from transformers import AutoModelForCausalLM, AutoTokenizer

from tenant_isolation import TenantIsolation

MODEL = os.environ.get("MODEL", "Qwen/Qwen2.5-0.5B-Instruct")
ISOLATION = os.environ.get("ISOLATION", "0") == "1"

tok = AutoTokenizer.from_pretrained(MODEL)
model = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.float16).cuda().eval()
iso = TenantIsolation(enabled=ISOLATION)
gpu_lock = threading.Lock()
app = FastAPI()


class GenRequest(BaseModel):
    tenant: str
    prompt: str
    max_new_tokens: int = 16


@app.post("/generate")
def generate(req: GenRequest):
    with gpu_lock:
        t0 = time.perf_counter()
        with iso.request(req.tenant), torch.inference_mode():
            msgs = [{"role": "user", "content": req.prompt}]
            text = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
            enc = tok(text, return_tensors="pt").to("cuda")
            out = model.generate(**enc, max_new_tokens=req.max_new_tokens,
                                 min_new_tokens=req.max_new_tokens, do_sample=False)
            reply = tok.decode(out[0, enc["input_ids"].shape[1]:], skip_special_tokens=True)
            del out, enc
        return {"tenant": req.tenant, "reply": reply, "isolation": ISOLATION,
                "server_ms": (time.perf_counter() - t0) * 1e3}


@app.get("/stats")
def stats():
    ms = [s["ms"] for s in iso.stats]
    return {"isolation": ISOLATION, "scrubs": len(ms),
            "scrub_mean_ms": statistics.mean(ms) if ms else 0.0,
            "scrub_bytes_mean": statistics.mean(s["bytes"] for s in iso.stats) if ms else 0}
