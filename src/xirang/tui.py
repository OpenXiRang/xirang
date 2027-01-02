"""Reactive multi-target PriceABI budget workbench (ran tui) and interactive HTML exporter."""
from __future__ import annotations

import html
import json
from dataclasses import dataclass, field

from xirang.core import VERSION


@dataclass(frozen=True, slots=True)
class TargetBudget:
    target: str
    unit: str
    area: float
    power_mw: float
    fmax_mhz: float
    pads_used: int
    pads_max: int


@dataclass(frozen=True, slots=True)
class InstanceBudget:
    name: str
    kind: str
    area_scale: float = 1.0
    power_mw: float = 0.25
    pads: int = 8
    addr: int = 0
    size: int = 0x1000
    enabled: bool = True
    weights: dict[str, float] = field(default_factory=dict)


class BudgetViewModel:
    """Pure MVU budget model recomputing 4-target metrics in < 1 ms."""

    def __init__(
        self,
        chip: str,
        budgets: list[TargetBudget],
        instances: list[InstanceBudget] | None = None,
        *,
        param_schema: list[dict[str, object]] | None = None,
        guards: list[dict[str, object]] | None = None,
        constraints: list[dict[str, object]] | None = None,
    ) -> None:
        self.chip = chip
        self.budgets = budgets
        self.instances = instances or [
            InstanceBudget("cpu", "core", 0.50, 0.90, 8, 0x00000000, 0x1000),
            InstanceBudget("sram", "mem", 0.30, 0.60, 0, 0x80000000, 0x10000),
            InstanceBudget("uart0", "io", 0.08, 0.25, 16, 0x10000000, 0x1000),
            InstanceBudget("gpio0", "io", 0.12, 0.35, 24, 0x10001000, 0x1000),
        ]
        self.param_schema = list(param_schema or [])
        self.guards = list(guards or [])
        self.constraints = list(constraints or [])

    def render_ansi(self) -> str:
        lines = [
            f"XiRang Budget Workbench - {self.chip}",
            f"{'Target':<12} | {'Area':>14} | {'Power':>8} | {'Fmax':>9} | {'Pads':>7}",
            "-" * 60,
        ]
        for b in self.budgets:
            lines.append(
                f"{b.target:<12} | {b.area:>9.1f} {b.unit:<4} | {b.power_mw:>5.2f} mW | {b.fmax_mhz:>5.1f} MHz | {b.pads_used:>3}/{b.pads_max:<3}"
            )
        if self.param_schema or self.constraints:
            lines.append(f"Dual-Barrier: {len(self.param_schema)} params, {len(self.guards)} guards, {len(self.constraints)} constraints")
        return "\n".join(lines)

    def export_html(self) -> str:
        base_json = json.dumps([
            {
                "target": b.target,
                "unit": b.unit,
                "area": b.area,
                "power_mw": b.power_mw,
                "fmax_mhz": b.fmax_mhz,
                "pads_used": b.pads_used,
                "pads_max": b.pads_max,
            }
            for b in self.budgets
        ])
        inst_json = json.dumps([
            {
                "name": i.name,
                "kind": i.kind,
                "area_scale": i.area_scale,
                "power_mw": i.power_mw,
                "pads": i.pads,
                "addr": i.addr,
                "size": i.size,
                "enabled": i.enabled,
            }
            for i in self.instances
        ])
        rows = "\n".join(
            f"<tr><td>{html.escape(b.target)}</td><td>{b.area:.1f} {html.escape(b.unit)}</td>"
            f"<td>{b.power_mw:.2f} mW</td><td>{b.fmax_mhz:.1f} MHz</td><td>{b.pads_used}/{b.pads_max}</td></tr>"
            for b in self.budgets
        )
        inst_checks = "\n".join(
            f'<label class="chip-tgl"><input type="checkbox" data-inst="{html.escape(i.name)}"'
            f'{" checked" if i.enabled else ""} onchange="recompute()"> '
            f'<span>{html.escape(i.name)}</span></label>'
            for i in self.instances
        )
        param_controls = []
        for ps in self.param_schema:
            pname = html.escape(str(ps.get("name", "")))
            ptype = str(ps.get("type", "int"))
            default = ps.get("default", "")
            if ptype == "choice" and isinstance(ps.get("values"), list):
                opts = "".join(
                    f'<option value="{html.escape(str(v))}"'
                    f'{" selected" if str(v) == str(default) else ""}>{html.escape(str(v))}</option>'
                    for v in ps["values"]
                )
                param_controls.append(
                    f'<label class="param-ctl"><span>{pname}</span> '
                    f'<select data-param="{pname}" onchange="recompute()">{opts}</select></label>'
                )
            elif ptype == "bool":
                chk = " checked" if default else ""
                param_controls.append(
                    f'<label class="chip-tgl"><input type="checkbox" data-param="{pname}"'
                    f'{chk} onchange="recompute()"> <span>{pname}</span></label>'
                )
            else:
                rng = ps.get("range") or []
                min_a = f' min="{rng[0]}"' if len(rng) >= 1 else ""
                max_a = f' max="{rng[1]}"' if len(rng) >= 2 else ""
                param_controls.append(
                    f'<label class="param-ctl"><span>{pname}</span> '
                    f'<input type="number" data-param="{pname}" value="{html.escape(str(default))}"'
                    f'{min_a}{max_a} oninput="recompute()"></label>'
                )
        param_html = ("\n".join(param_controls)) if param_controls else ""
        param_json = json.dumps(self.param_schema)
        guards_json = json.dumps(self.guards)
        constraints_json = json.dumps(self.constraints)
        return f'''<!doctype html>
<html lang="en" data-theme="system">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(self.chip)} - XiRang Budget</title>
<style>
:root {{ --bg:#f5f3ee; --fg:#1d1e22; --card:#ffffff; --line:#d6d0c4; --acc:#245d50; --muted:#5a5d63; --warn:#b45309; }}
@media (prefers-color-scheme: dark) {{
  :root[data-theme="system"] {{ --bg:#121417; --fg:#e8e6e1; --card:#1b1e23; --line:#2f343c; --acc:#52b79c; --muted:#9ea3ac; --warn:#f59e0b; }}
}}
:root[data-theme="dark"] {{ --bg:#121417; --fg:#e8e6e1; --card:#1b1e23; --line:#2f343c; --acc:#52b79c; --muted:#9ea3ac; --warn:#f59e0b; }}
:root[data-theme="light"] {{ --bg:#f5f3ee; --fg:#1d1e22; --card:#ffffff; --line:#d6d0c4; --acc:#245d50; --muted:#5a5d63; --warn:#b45309; }}
* {{ box-sizing:border-box; min-width:0; }}
html, body {{ margin:0; padding:0; background:var(--bg); color:var(--fg); font-family:ui-sans-serif,system-ui,sans-serif; font-variant-ligatures:no-contextual; user-select:none; -webkit-user-select:none; overflow-x:hidden; }}
code, pre {{ user-select:text; -webkit-user-select:text; overflow-wrap:anywhere; }}
::-webkit-scrollbar {{ width:8px; height:8px; }}
::-webkit-scrollbar-track {{ background:transparent; }}
::-webkit-scrollbar-thumb {{ background:var(--line); border-radius:4px; }}
@supports not selector(::-webkit-scrollbar) {{
  html {{ scrollbar-width:thin; scrollbar-color:var(--line) transparent; }}
}}
header {{ display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; padding:16px 20px; border-bottom:1px solid var(--line); background:var(--card); }}
.brand {{ display:flex; align-items:center; gap:10px; font-weight:700; letter-spacing:0.02em; }}
.ctrl {{ display:flex; flex-wrap:wrap; gap:8px; }}
.btn {{ appearance:none; background:var(--bg); color:var(--fg); border:1px solid var(--line); border-radius:6px; padding:6px 12px; font-size:13px; cursor:pointer; }}
.btn[data-active="1"] {{ background:var(--acc); color:#fff; border-color:var(--acc); }}
main {{ width:100%; max-width:960px; margin:20px auto; padding:0 16px; }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px; overflow:hidden; position:relative; }}
.card::before {{ content:""; position:absolute; left:0; top:12px; bottom:12px; width:3px; border-radius:2px; background:var(--acc); }}
h1 {{ font-size:18px; margin:0 0 12px 10px; }}
.knobs {{ display:flex; flex-wrap:wrap; align-items:center; gap:10px; margin:0 0 14px 10px; font-size:12px; color:var(--muted); }}
.chip-tgl {{ display:inline-flex; align-items:center; gap:4px; padding:4px 8px; border:1px solid var(--line); border-radius:6px; background:var(--bg); color:var(--fg); cursor:pointer; }}
.chip-tgl input {{ accent-color:var(--acc); margin:0; }}
.freq-wrap {{ display:inline-flex; align-items:center; gap:8px; margin-left:auto; }}
.freq-wrap input {{ accent-color:var(--acc); width:110px; }}
.tbl-wrap {{ overflow-x:auto; }}
table {{ width:100%; border-collapse:collapse; font-size:13px; }}
th, td {{ padding:10px 8px; border-bottom:1px solid var(--line); text-align:center; white-space:nowrap; }}
@media (max-width:520px) {{ main {{ padding:0 8px; margin:12px auto; }} .card {{ padding:12px 8px; }} th, td {{ padding:8px 4px; font-size:11px; white-space:normal; word-break:break-word; }} header {{ padding:12px; }} .freq-wrap {{ margin-left:0; }} }}
th {{ color:var(--muted); font-weight:600; }}
footer {{ margin-top:14px; font-size:12px; color:var(--muted); display:flex; justify-content:space-between; flex-wrap:wrap; gap:8px; }}
.badge-ok {{ color:var(--acc); font-weight:600; }}
.badge-warn {{ color:var(--warn); font-weight:600; }}
.param-bar {{ display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin-bottom:14px; }}
.param-ctl {{ display:inline-flex; align-items:center; gap:6px; font-size:.86rem; color:var(--muted); }}
.param-ctl input, .param-ctl select {{ background:var(--bg); color:var(--fg); border:1px solid var(--line); border-radius:6px; padding:4px 8px; font:inherit; }}
.param-ctl option:disabled {{ color:var(--muted); opacity:.45; }}
</style>
</head>
<body>
<header>
  <div class="brand">
    <svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M3 12C3 7 7 3 12 3s9 4 9 9-4 9-9 9S3 17 3 12Z" fill="none" stroke="currentColor" stroke-width="2"/>
      <path d="M7 12h10M12 7v10" stroke="var(--acc)" stroke-width="2" stroke-linecap="round"/>
    </svg>
    <span data-i18n="title">XiRang Budget</span>
  </div>
  <div class="ctrl">
    <button class="btn" type="button" onclick="setTheme('system')" data-t="system">System</button>
    <button class="btn" type="button" onclick="setTheme('light')" data-t="light">Light</button>
    <button class="btn" type="button" onclick="setTheme('dark')" data-t="dark">Dark</button>
    <button class="btn" type="button" onclick="setTheme('scheduled')" data-t="scheduled">Auto</button>
    <select class="btn" id="boardSel" onchange="recompute()" aria-label="Board">
      <option value="ecp5-85f">ECP5-85F (83.6K LUT4)</option>
      <option value="pi-zn020">ALINX PI-ZN020 (53.2K LUT6)</option>
      <option value="ax7203" selected>ALINX AX7203 (134.6K LUT6)</option>
    </select>
    <select class="btn" id="tzSel" onchange="applyTz()" aria-label="Timezone">
      <option value="auto">Auto TZ</option>
      <option value="UTC">UTC</option>
      <option value="Asia/Shanghai">Asia/Shanghai</option>
      <option value="Asia/Tokyo">Asia/Tokyo</option>
      <option value="America/Los_Angeles">America/Los_Angeles</option>
      <option value="Europe/London">Europe/London</option>
    </select>
    <button class="btn" type="button" onclick="toggleLang()" id="langBtn">中文 / EN</button>
  </div>
</header>
<main>
  <div class="card">
    <h1>{html.escape(self.chip)}</h1>
    <div class="knobs">
      {inst_checks}
      <label class="freq-wrap"><span data-i18n="lblFreq">Target</span>: <input id="freqSlider" type="range" min="50" max="200" step="10" value="100" oninput="recompute()"> <strong id="freqVal">100 MHz</strong></label>
    </div>
    <div class="param-bar">{param_html}</div>
    <div class="tbl-wrap">
      <table>
        <thead><tr><th data-i18n="colT">Target</th><th data-i18n="colA">Area</th><th data-i18n="colP">Power</th><th data-i18n="colF">Fmax</th><th data-i18n="colPad">Pads</th></tr></thead>
        <tbody id="budgetRows">{rows}</tbody>
      </table>
    </div>
    <footer><span id="tzInfo"></span><span id="mapStatus" class="badge-ok">ADDR: OK</span><span id="paramStatus" class="badge-ok">XR-PARAM-001: OK</span><span>OpenXiRang v{VERSION}</span></footer>
  </div>
</main>
<script>
const BASE_TARGETS = {base_json};
const INSTANCES = {inst_json};
const PARAMS = {param_json};
const GUARDS = {guards_json};
const CONSTRAINTS = {constraints_json};
const I18N = {{
  en: {{ title: "XiRang Budget", colT: "Target", colA: "Area", colP: "Power", colF: "Fmax", colPad: "Pads", lblFreq: "Clock" }},
  zh: {{ title: "息壤预算台", colT: "目标", colA: "面积", colP: "功耗", colF: "主频", colPad: "焊盘", lblFreq: "目标主频" }}
}};
let lang = (navigator.language || "en").toLowerCase().startsWith("zh") ? "zh" : "en";
function applyLang() {{
  document.documentElement.lang = lang;
  const d = I18N[lang];
  document.querySelectorAll("[data-i18n]").forEach(el => {{ el.textContent = d[el.dataset.i18n]; }});
}}
function toggleLang() {{ lang = lang === "zh" ? "en" : "zh"; applyLang(); }}
function recompute() {{
  const freq = parseInt(document.getElementById("freqSlider").value || "100", 10);
  document.getElementById("freqVal").textContent = freq + " MHz";
  let scale = 0, pads = 0;
  const active = [];
  INSTANCES.forEach(inst => {{
    const el = document.querySelector(`[data-inst="${{inst.name}}"]`);
    if (el && el.checked) {{
      scale += inst.area_scale;
      pads += inst.pads;
      active.push(inst);
    }}
  }});
  const fScale = freq / 100.0;
  let conflicts = 0;
  for (let i = 0; i < active.length; i++) {{
    for (let j = i + 1; j < active.length; j++) {{
      const a = active[i], b = active[j];
      if (a.size > 0 && b.size > 0 && a.addr < b.addr + b.size && b.addr < a.addr + a.size) conflicts++;
    }}
  }}
  const tb = document.getElementById("budgetRows");
  tb.innerHTML = BASE_TARGETS.map(t => {{
    const area = (t.area * scale).toFixed(1);
    const pwr = (t.power_mw * scale * fScale).toFixed(2);
    const cls = freq > t.fmax_mhz ? ' class="badge-warn"' : '';
    return `<tr><td>${{t.target}}</td><td>${{area}} ${{t.unit}}</td><td>${{pwr}} mW</td><td${{cls}}>${{t.fmax_mhz.toFixed(1)}} MHz</td><td>${{pads}}/${{t.pads_max}}</td></tr>`;
  }}).join("");
  const ms = document.getElementById("mapStatus");
  ms.textContent = conflicts === 0 ? "ADDR: OK" : `ADDR: ${{conflicts}} CONFLICT`;
  ms.className = conflicts === 0 ? "badge-ok" : "badge-warn";
  const vals = {{}};
  PARAMS.forEach(p => {{
    const el = document.querySelector(`[data-param="${{p.name}}"]`);
    if (!el) return;
    if (p.type === "bool") vals[p.name] = el.checked;
    else if (p.type === "int") vals[p.name] = parseInt(el.value || "0", 10);
    else vals[p.name] = el.value;
  }});
  // Enforce guard narrowing dynamically on <select> options
  let pErrs = 0;
  PARAMS.forEach(p => {{
    const el = document.querySelector(`[data-param="${{p.name}}"]`);
    if (!el) return;
    if (p.type === "int" && Array.isArray(p.range)) {{
      if (vals[p.name] < p.range[0] || vals[p.name] > p.range[1]) pErrs++;
    }}
    if (p.type === "choice") {{
      Array.from(el.options).forEach(opt => {{ opt.disabled = false; }});
    }}
  }});
  GUARDS.forEach(g => {{
    const when = g.when || {{}};
    const hit = Object.entries(when).every(([k, v]) => String(vals[k]) === String(v));
    if (!hit) return;
    Object.entries(g.narrow || {{}}).forEach(([k, allowed]) => {{
      const el = document.querySelector(`[data-param="${{k}}"]`);
      const allowSet = new Set((allowed || []).map(x => String(x)));
      if (el && el.tagName === "SELECT") {{
        Array.from(el.options).forEach(opt => {{
          if (!allowSet.has(opt.value)) opt.disabled = true;
        }});
        if (!allowSet.has(el.value)) pErrs++;
      }} else if (el && !allowSet.has(String(vals[k]))) {{
        pErrs++;
      }}
    }});
  }});
  CONSTRAINTS.forEach(c => {{
    if (c.pow2 && vals[c.pow2] > 0 && (vals[c.pow2] & (vals[c.pow2] - 1)) !== 0) pErrs++;
    if (c.when && c.then) {{
      const hit = Object.entries(c.when).every(([k, v]) => String(vals[k]) === String(v));
      if (hit && Object.entries(c.then).some(([k, v]) => String(vals[k]) !== String(v))) pErrs++;
    }}
  }});
  const ps = document.getElementById("paramStatus");
  if (ps) {{
    ps.textContent = pErrs === 0 ? "XR-PARAM-001: OK" : `XR-PARAM-001: ${{pErrs}} VIOLATION`;
    ps.className = pErrs === 0 ? "badge-ok" : "badge-warn";
  }}
}}
function applyScheduled() {{
  const h = new Date().getHours();
  document.documentElement.dataset.theme = (h >= 19 || h < 7) ? "dark" : "light";
}}
function setTheme(t) {{
  sessionStorage.setItem("xr_theme", t);
  if (t === "scheduled") applyScheduled(); else document.documentElement.dataset.theme = t;
  document.querySelectorAll("[data-t]").forEach(b => {{ b.dataset.active = b.dataset.t === t ? "1" : "0"; }});
}}
document.addEventListener("dragstart", e => {{ if (["IMG","SVG","A","CANVAS"].includes((e.target.tagName||"").toUpperCase())) e.preventDefault(); }});
document.addEventListener("keydown", e => {{
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a") {{
    const tag = (document.activeElement?.tagName || "").toUpperCase();
    if (!["INPUT","TEXTAREA","PRE","CODE"].includes(tag)) e.preventDefault();
  }}
}});
setTheme(sessionStorage.getItem("xr_theme") || "system");
applyLang();
recompute();
function applyTz() {{
  const sel = document.getElementById("tzSel");
  const v = (sel && sel.value && sel.value !== "auto") ? sel.value : (Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC");
  document.getElementById("tzInfo").textContent = v;
}}
applyTz();
</script>
</body>
</html>
'''
