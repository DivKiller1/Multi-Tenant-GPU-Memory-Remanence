# GPU Tenant Isolation dashboard

`gpu_tenant_isolation.html` is a single self-contained page: open it in a browser, attach it, or serve it from GitHub Pages. All data is inlined; only d3 and the fonts load from public CDNs.

It shows:
- the Tesla T4 cross-process study (the process boundary holds);
- the in-process leak in a real LLM serving loop and the TenantIsolation fix;
- the fix's cost (scrub time, two-tenant load test);
- the agent gateway's label-blind AgentDojo baseline.

## Rebuild after new results

```bash
python dashboard/build_dashboard_data.py   # raw results -> dashboard/data/*.json
python dashboard/build_standalone.py       # data + index.html -> gpu_tenant_isolation.html
```

| File | Role |
|---|---|
| `build_dashboard_data.py` | Reads `experiments/t4-remanence/results/raw/`, `experiments/inprocess_isolation/results/` and `external_validation/results/`, writes one JSON dataset per section |
| `data/*.json` | The datasets (`rows` plus the script and inputs that made them) |
| `index.html` | Page markup and drawing code, shared with the live claude.ai dashboard |
| `build_standalone.py` | Inlines the data and a small runtime shim into the standalone page |
| `gpu_tenant_isolation.html` | The exported page |
