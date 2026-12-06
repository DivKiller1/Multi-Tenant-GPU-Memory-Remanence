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
    color-scheme: light;
    --color-fg: #111111; --color-fg-muted: #555555; --color-bg: #ffffff; --color-panel: #ffffff;
    --color-border-line: #c8c8c8; --color-ok: #1b6b3a; --color-warn: #8a5a00; --color-bad: #b3261e;
    --c1: #12355b; --c2: #8a5a00; --c3: #555555;
    --font-anthropic-sans: "Segoe UI", Arial, Helvetica, sans-serif;
    --font-mono: Consolas, "Courier New", monospace;
    --cds-font-size-caption: 0.8125rem; --cds-font-size-body: 1rem; --cds-font-size-heading: 1.3rem; --cds-font-size-title: 2rem;
    --cds-font-weight-medium: 600;
    --cds-gap-xs: 4px; --cds-gap-sm: 8px; --cds-gap-md: 16px; --cds-gap-lg: 24px; --cds-gap-xl: 40px;
    --cds-pad-xs: 4px; --cds-pad-sm: 8px; --cds-pad-md: 12px; --cds-pad-lg: 20px; --cds-pad-xl: 32px;
    --cds-radius: 2px;
    --cds-chart-muted: #8a8a8a; --cds-chart-grid: #e6e6e6; --cds-chart-axis: #8a8a8a; --cds-chart-reference: #777777;
    --cds-text-secondary: #444444;
    --cds-surface-popover: #ffffff; --cds-border: #888888; --cds-shadow-popover: none;
  }
  :root[data-theme="dark"] {
    color-scheme: dark;
    --color-fg: #e8e8e8; --color-fg-muted: #a3a3a3; --color-bg: #111317; --color-panel: #181b20;
    --color-border-line: #3a3d44; --color-ok: #5fd08a; --color-warn: #e0a84a; --color-bad: #ff7b72;
    --c1: #8fb4e8; --c2: #e0a84a; --c3: #a3a3a3;
    --cds-chart-muted: #7d8189; --cds-chart-grid: #262a31; --cds-chart-axis: #7d8189; --cds-chart-reference: #8b9099;
    --cds-text-secondary: #c2c2c2;
    --cds-surface-popover: #1f2227; --cds-border: #6b7078;
  }
  .theme-toggle { position: fixed; top: 12px; right: 16px; z-index: 5; font: inherit; font-size: 0.8125rem; cursor: pointer;
    color: var(--color-fg); background: var(--color-panel); border: 1px solid var(--color-fg-muted); border-radius: 2px; padding: 4px 10px; }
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

THEME_JS = """
<script>
  (() => {
    const root = document.documentElement, btn = document.getElementById('theme-toggle');
    const apply = (t) => { if (t === 'dark') root.setAttribute('data-theme', 'dark'); else root.removeAttribute('data-theme'); btn.textContent = t === 'dark' ? 'Light mode' : 'Dark mode'; btn.setAttribute('aria-pressed', t === 'dark'); };
    let t = 'light'; try { t = localStorage.getItem('gi-theme') || 'light'; } catch (e) {}
    apply(t);
    btn.addEventListener('click', () => { t = t === 'dark' ? 'light' : 'dark'; try { localStorage.setItem('gi-theme', t); } catch (e) {} apply(t); });
  })();
</script>
"""

page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>GPU Tenant Isolation</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/d3/7.9.0/d3.min.js"></script>
{TOKENS}
</head>
<body>
{SHIM.replace("__DATA__", json.dumps(data, separators=(",", ":")))}
<button class="theme-toggle" id="theme-toggle" type="button">Dark mode</button>
<div id="dash-root">
{body}
<p class="gi-foot">Results dashboard. Data built from the raw result files by
dashboard/build_dashboard_data.py; regenerate with dashboard/build_standalone.py.</p>
</div>
<script>dash._run();</script>
{THEME_JS}

</body>
</html>
"""
OUT.write_text(page, encoding="utf-8")
print(f"wrote {OUT} ({len(page) // 1024} KiB, {len(data)} datasets)")
