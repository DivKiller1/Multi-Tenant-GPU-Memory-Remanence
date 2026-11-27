"""
build_standalone.py — Export the dashboard as one self-contained HTML file.

    python dashboard/build_dashboard_data.py     # 1. rebuild datasets from raw results
    python dashboard/build_standalone.py         # 2. write dashboard/gpu_tenant_isolation.html

The output opens from disk or GitHub Pages with no server or account: the datasets
are inlined, d3 loads from a pinned CDN, and a small shim stands in for the
dashboard runtime (dash.data / dash.calc / dash.draw). The page markup and drawing
code are reused unchanged from dashboard/index.html.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = (HERE / "index.html").read_text(encoding="utf-8")
OUT = HERE / "gpu_tenant_isolation.html"

data = {}
updated = None
for f in sorted((HERE / "data").glob("*.json")):
    doc = json.loads(f.read_text(encoding="utf-8"))
    data[f.stem] = doc["rows"]

body = re.sub(r'<meta name="dash-[^"]+"(?: content="[^"]*")?>\s*', "", SRC)

TOKENS = """
<style>
  :root {
    --color-fg: #1d2129; --color-fg-muted: #5d6573; --color-bg: #f7f8fa; --color-panel: #ffffff;
    --color-border-line: #e1e4ea; --color-ok: #1f7a4d; --color-warn: #a86512; --color-bad: #c23b32;
    --c1: #3b62c4; --c2: #7a5bc0; --c3: #2f8f8a;
    --font-anthropic-sans: "Inter", system-ui, -apple-system, "Segoe UI", sans-serif;
    --font-anthropic-serif: "Source Serif 4", Georgia, "Times New Roman", serif;
    --cds-font-size-caption: 0.8125rem; --cds-font-size-body: 1rem; --cds-font-size-heading: 1.25rem; --cds-font-size-title: 2rem;
    --cds-font-weight-medium: 600;
    --cds-gap-xs: 4px; --cds-gap-sm: 8px; --cds-gap-md: 16px; --cds-gap-lg: 24px; --cds-gap-xl: 40px;
    --cds-pad-xs: 4px; --cds-pad-sm: 8px; --cds-pad-md: 12px; --cds-pad-lg: 20px; --cds-pad-xl: 32px;
    --cds-radius: 10px;
    --cds-chart-muted: #9aa3b2; --cds-chart-grid: #eceef2; --cds-chart-axis: #c6cbd4; --cds-chart-reference: #8b93a1;
    --cds-text-secondary: #5d6573;
    --cds-surface-popover: #ffffff; --cds-border: #d5d9e0; --cds-shadow-popover: 0 4px 16px rgba(20, 28, 45, 0.12);
  }
  @media (prefers-color-scheme: dark) {
    :root:not([data-theme="light"]) {
      --color-fg: #e6e8ec; --color-fg-muted: #9ba3b0; --color-bg: #14161b; --color-panel: #1c1f26;
      --color-border-line: #2c313b; --color-ok: #4cc38a; --color-warn: #e0a24a; --color-bad: #f0726a;
      --c1: #7d9cf0; --c2: #ab93e8; --c3: #5cc2bc;
      --cds-chart-muted: #6b7280; --cds-chart-grid: #262a33; --cds-chart-axis: #3a404b; --cds-chart-reference: #7b8494;
      --cds-text-secondary: #9ba3b0; --cds-surface-popover: #232731; --cds-border: #353b47;
      --cds-shadow-popover: 0 4px 16px rgba(0, 0, 0, 0.45); color-scheme: dark;
    }
  }
  :root[data-theme="dark"] {
    --color-fg: #e6e8ec; --color-fg-muted: #9ba3b0; --color-bg: #14161b; --color-panel: #1c1f26;
    --color-border-line: #2c313b; --color-ok: #4cc38a; --color-warn: #e0a24a; --color-bad: #f0726a;
    --c1: #7d9cf0; --c2: #ab93e8; --c3: #5cc2bc;
    --cds-chart-muted: #6b7280; --cds-chart-grid: #262a33; --cds-chart-axis: #3a404b; --cds-chart-reference: #7b8494;
    --cds-text-secondary: #9ba3b0; --cds-surface-popover: #232731; --cds-border: #353b47;
    --cds-shadow-popover: 0 4px 16px rgba(0, 0, 0, 0.45); color-scheme: dark;
  }
  html, body { margin: 0; background: var(--color-bg); color: var(--color-fg); font-family: var(--font-anthropic-sans); }
  #dash-root { max-width: 1120px; margin: 0 auto; padding-block: 32px 48px;
    padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px)); }
  .gi-foot { margin-top: 40px; color: var(--color-fg-muted); font-size: 0.8125rem; }
</style>
"""

SHIM = """
<script>
  // Minimal stand-in for the dashboard runtime: static data, calcs, drawings.
  window.DASH_DATA = __DATA__;
  window.dash = (() => {
    const calcs = {}, draws = {}, cache = {};
    const data = (id) => {
      if (id in DASH_DATA) return {status: 'ok', data: DASH_DATA[id]};
      if (id in calcs) {
        if (!(id in cache)) cache[id] = calcs[id].fn(...calcs[id].inputs.map((i) => data(i).data));
        return {status: 'ok', data: cache[id]};
      }
      return {status: 'missing', data: []};
    };
    const run = () => Object.entries(draws).forEach(([name, fn]) =>
      document.querySelectorAll(`[data-draw="${name}"]`).forEach((el) => fn(el)));
    let t;
    window.addEventListener('resize', () => { clearTimeout(t); t = setTimeout(run, 150); });
    return {
      data, colors: ['var(--c1)', 'var(--c2)', 'var(--c3)'],
      calc: (id, o) => { calcs[id] = o; },
      draw: (name, fn) => { draws[name] = fn; },
      onData: (fn) => fn(), params: () => ({}), setParams() {}, setLink() {}, refresh() {},
      _run: run,
    };
  })();
</script>
"""

page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>GPU Tenant Isolation</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600&family=Source+Serif+4:wght@400&display=swap">
<script src="https://cdnjs.cloudflare.com/ajax/libs/d3/7.9.0/d3.min.js"></script>
{TOKENS}
</head>
<body>
{SHIM.replace("__DATA__", json.dumps(data, separators=(",", ":")))}
<div id="dash-root">
{body}
<p class="gi-foot">Static export of the GPU Tenant Isolation dashboard. Data built from the raw result files by
dashboard/build_dashboard_data.py; regenerate with dashboard/build_standalone.py.</p>
</div>
<script>dash._run();</script>
</body>
</html>
"""
OUT.write_text(page, encoding="utf-8")
print(f"wrote {OUT} ({len(page) // 1024} KiB, {len(data)} datasets)")
