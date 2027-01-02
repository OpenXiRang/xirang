"""硬件情况导出矩阵：SVG 框图、KiCad 符号、ECOS 焊盘需求 CSV、硬件清单 SBOM 与智能体 Skill。

所有导出目标共享同一份 `Resolved` 解析模型与确定性参考引脚编号（`pinout_of`），
并在 `pinout.from:` 提供 ECOS `pad-ring.json` 或 `pinout.yaml` 时自动覆盖。
"""
import csv
import html
import io
import json
import pathlib
import yaml

from xirang.core.manifest import Bad

from .chip import devices
from .doc import to_doc
from .target import Ctx, target
from .view import endpoints


def _load_pinout_doc(ctx: Ctx) -> tuple[dict[str, dict], dict, str]:
    """读取 `pinout.from:`（ECOS pad-ring.json、平铺 pinout.yaml 或声明式 FPGA 板卡 YAML）。"""
    top = ctx.pkgs.get(ctx.res.top)
    po = top.pinout() if top else {}
    src = po.get("from")
    if not src:
        return {}, {}, "Reference pinout (deterministic)"
    p = pathlib.Path(src)
    if not p.is_absolute() and top is not None:
        p = (top.root / p).resolve()
    if not p.is_file():
        raise Bad(f"找不到 pinout.from 文件：{p}")
    if p.suffix.lower() == ".json":
        data = json.loads(p.read_text(encoding="utf-8"))
        pads = data.get("pads") if isinstance(data, dict) else data
        out = {}
        for pad in pads or []:
            net = pad.get("net")
            if net:
                out[net] = {
                    "pin": str(pad.get("pinNumber") or pad.get("padNumber") or ""),
                    "pad_number": pad.get("padNumber"),
                    "pad_cell": pad.get("padCell") or "",
                    "direction": pad.get("direction") or "",
                    "type": pad.get("type") or "signal",
                }
        return out, {}, f"{p.name}"
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    out: dict[str, dict] = {}
    meta: dict = {}
    if isinstance(data, dict) and isinstance(data.get("pins"), dict):
        meta = {k: v for k, v in data.items() if k != "pins"}
        def_io = str(data.get("default_iostandard") or "")
        for net, spec in data["pins"].items():
            if isinstance(spec, dict):
                out[str(net)] = {
                    "pin": str(spec.get("pin") or ""),
                    "pad_cell": str(spec.get("pad_cell") or ""),
                    "direction": str(spec.get("direction") or ""),
                    "type": str(spec.get("type") or "signal"),
                    "iostandard": str(spec.get("iostandard") or def_io),
                    "pullup": bool(spec.get("pullup", False)),
                    "slew": str(spec.get("slew") or ""),
                    "drive": spec.get("drive"),
                }
            else:
                out[str(net)] = {
                    "pin": str(spec),
                    "pad_cell": "",
                    "direction": "",
                    "type": "signal",
                    "iostandard": def_io,
                    "pullup": False,
                    "slew": "",
                    "drive": None,
                }
        return out, meta, f"{p.name}"
    for net, pin in data.items():
        if isinstance(pin, dict):
            out[str(net)] = {
                "pin": str(pin.get("pin") or ""),
                "pad_cell": str(pin.get("pad_cell") or ""),
                "direction": str(pin.get("direction") or ""),
                "type": str(pin.get("type") or "signal"),
                "iostandard": str(pin.get("iostandard") or ""),
                "pullup": bool(pin.get("pullup", False)),
                "slew": str(pin.get("slew") or ""),
                "drive": pin.get("drive"),
            }
        else:
            out[str(net)] = {
                "pin": str(pin), "pad_cell": "", "direction": "", "type": "signal",
                "iostandard": "", "pullup": False, "slew": "", "drive": None,
            }
    return out, meta, f"{p.name}"


def _load_pinout_override(ctx: Ctx) -> tuple[dict[str, dict], str]:
    """兼容接口：返回 (net -> 条目, 来源描述)。"""
    ov, _, src = _load_pinout_doc(ctx)
    return ov, src


def board_meta_of(ctx: Ctx) -> dict:
    """读取 `pinout.from:` 携带的声明式板卡元信息（part/clocks/bitstream/resources）。"""
    _, meta, _ = _load_pinout_doc(ctx)
    return meta


def pinout_of(ctx: Ctx) -> tuple[list[dict], str]:
    """生成确定性参考引脚表：支持实例级显式 `pins:`、板卡 YAML BGA 管脚与 `pinout.from:` 覆盖。"""
    overrides, meta, source = _load_pinout_doc(ctx)
    def_io = str(meta.get("default_iostandard") or "")
    used: dict[str, str] = {}
    rows: list[dict] = []

    def _add_sys(net: str, default_pin: str, pad_cell: str, kind: str, note: str) -> None:
        ov = overrides.get(net) or {}
        pin_no = str(ov["pin"]) if ov.get("pin") else default_pin
        if pin_no in used:
            raise Bad(f"XR-PIN-001 物理引脚号 {pin_no} 被多个信号重复占用：{used[pin_no]} 与 {net}")
        used[pin_no] = net
        rows.append({
            "pin": pin_no, "net": net, "ip": "system",
            "direction": ov.get("direction") or "input",
            "pad_cell": ov.get("pad_cell") or pad_cell,
            "kind": kind, "note": note,
            "allocation": "imported" if ov.get("pin") else "system",
            "modes": [],
            "iostandard": ov.get("iostandard") or def_io,
            "pullup": bool(ov.get("pullup", False)),
            "slew": ov.get("slew") or "",
            "drive": ov.get("drive"),
        })

    if "sys_clk_p" in overrides and "clk" not in overrides:
        _add_sys("sys_clk_p", "1", "tc_io_xtl_pad", "clock", "differential system clock (+)")
        if "sys_clk_n" in overrides:
            _add_sys("sys_clk_n", "3", "tc_io_xtl_pad", "clock", "differential system clock (-)")
    else:
        _add_sys("clk", "1", "tc_io_xtl_pad", "clock", "system clock")
    _add_sys("rst_n", "2", "tc_io_in_pad", "reset", "active-low reset")

    pending: list[dict] = []
    for _, inst in ctx.res.walk():
        pkg = ctx.pkgs.get(inst.of)
        if pkg is None:
            continue
        pmap = getattr(inst, "pin_map", {}) or {}
        pmodes = list(getattr(inst, "pin_modes", []) or [])
        for ep_name, shape, note in endpoints(pkg):
            if shape == "txn/manager":
                continue
            net = f"{inst.name}_{ep_name}" if len(ctx.res.instances) > 1 else ep_name
            direction = "output" if shape.startswith("event/") else "bidirectional"
            pad_cell = "tc_io_out_pad" if direction == "output" else "tc_io_inout_pad"
            ov = overrides.get(net) or overrides.get(ep_name)
            exp_pin = pmap.get(ep_name) or pmap.get(net)
            pin_no = None
            alloc = "auto"
            if ov and ov.get("pin"):
                pin_no = str(ov["pin"])
                alloc = "imported"
            elif exp_pin is not None and str(exp_pin).lower() != "auto":
                pin_no = str(exp_pin)
                alloc = "explicit"
            if ov and ov.get("pad_cell"):
                pc = ov["pad_cell"]
                if direction == "output" and "in_pad" in pc:
                    raise Bad(f"XR-PIN-002 {net}: 输出端点不得绑定到纯输入焊盘 {pc}")
                if direction == "input" and "out_pad" in pc:
                    raise Bad(f"XR-PIN-002 {net}: 输入端点不得绑定到纯输出焊盘 {pc}")
            if pin_no is not None:
                if pin_no in used:
                    raise Bad(f"XR-PIN-001 物理引脚号 {pin_no} 被多个信号重复占用：{used[pin_no]} 与 {net}")
                used[pin_no] = net
            pending.append({
                "pin": pin_no,
                "net": net,
                "ip": inst.name,
                "direction": (ov or {}).get("direction") or direction,
                "pad_cell": (ov or {}).get("pad_cell") or pad_cell,
                "kind": shape,
                "note": note,
                "allocation": alloc,
                "modes": pmodes if shape.startswith("phys/") else [],
                "iostandard": (ov or {}).get("iostandard") or def_io,
                "pullup": bool((ov or {}).get("pullup", False)),
                "slew": (ov or {}).get("slew") or "",
                "drive": (ov or {}).get("drive"),
            })

    for pwr_net, pwr_type in (("VDD", "power"), ("VSS", "ground"), ("VDDIO", "power"), ("VSSIO", "ground")):
        ov = overrides.get(pwr_net)
        pin_no = str(ov["pin"]) if ov and ov.get("pin") else None
        alloc = "imported" if pin_no is not None else "auto"
        if pin_no is not None:
            if pin_no in used:
                raise Bad(f"XR-PIN-001 物理引脚号 {pin_no} 被多个信号重复占用：{used[pwr_net]} 与 {pwr_net}")
            used[pin_no] = pwr_net
        pending.append({
            "pin": pin_no,
            "net": pwr_net,
            "ip": "power",
            "direction": pwr_type,
            "pad_cell": f"tc_io_{pwr_type}_pad",
            "kind": pwr_type,
            "note": pwr_type,
            "allocation": alloc,
            "modes": [],
        })

    next_pin = 3
    for row in pending:
        if row["pin"] is None:
            while str(next_pin) in used:
                next_pin += 1
            row["pin"] = str(next_pin)
            used[row["pin"]] = row["net"]
            next_pin += 1
        rows.append(row)
    return rows, source


@target(name="svg", ext=".svg", desc="实例级框图与连线拓扑 SVG")
def to_svg(ctx: Ctx) -> str:
    devs = devices(ctx)
    n = max(1, len(devs))
    box_w, box_h, gap = 220, 96, 28
    cols = min(3, n)
    rows_n = (n + cols - 1) // cols
    width = 40 + cols * (box_w + gap)
    height = 96 + rows_n * (box_h + gap)
    L = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '  <style>',
        '    .bg { fill: #edefea; }',
        '    .hdr { font: 700 16px sans-serif; fill: #141917; }',
        '    .sub { font: 400 12px monospace; fill: #4e6b63; }',
        '    .card { fill: #ffffff; stroke: #4e6b63; stroke-width: 1.5; rx: 8; }',
        '    .name { font: 700 13px sans-serif; fill: #141917; }',
        '    .meta { font: 400 11px monospace; fill: #374151; }',
        '  </style>',
        f'  <rect class="bg" width="{width}" height="{height}"/>',
        f'  <text class="hdr" x="24" y="34">{html.escape(ctx.res.top)} · bus={html.escape(ctx.res.bus)}</text>',
        f'  <text class="sub" x="24" y="54">instances={len(devs)} area={ctx.res.area_um2:,.2f} um2</text>',
    ]
    for idx, d in enumerate(devs):
        c, r = idx % cols, idx // cols
        x = 24 + c * (box_w + gap)
        y = 76 + r * (box_h + gap)
        addr = f"{d.addr:#010x}" if d.addr is not None else "-"
        L += [
            f'  <rect class="card" x="{x}" y="{y}" width="{box_w}" height="{box_h}" rx="8"/>',
            f'  <text class="name" x="{x + 12}" y="{y + 24}">{html.escape(d.name)} : {html.escape(d.of)}</text>',
            f'  <text class="meta" x="{x + 12}" y="{y + 46}">addr: {addr}  size: {d.size:#x}</text>',
            f'  <text class="meta" x="{x + 12}" y="{y + 66}">knobs: {len(d.knobs)}</text>',
        ]
    L.append("</svg>")
    return "\n".join(L) + "\n"


@target(name="kicad", ext=".kicad_sym", desc="KiCad 8+ 原理图符号（可导入嘉立创专业版）")
def to_kicad(ctx: Ctx) -> str:
    pins, source = pinout_of(ctx)
    left = [p for p in pins if p["direction"] in ("input", "clock", "power")]
    right = [p for p in pins if p not in left]
    rows = max(len(left), len(right), 1)
    half_h = (rows + 1) * 2.54
    half_w = 15.24
    sym = ctx.res.top.replace(" ", "_")

    def _pin_sexpr(p: dict, x: float, y: float, angle: int) -> str:
        k_map = {"input": "input", "output": "output", "bidirectional": "bidirectional",
                 "power": "power_in", "ground": "power_in", "clock": "input"}
        etype = k_map.get(p["direction"], "passive")
        return (
            f'      (pin {etype} line (at {x:.2f} {y:.2f} {angle}) (length 5.08)\n'
            f'        (name "{p["net"]}" (effects (font (size 1.27 1.27))))\n'
            f'        (number "{p["pin"]}" (effects (font (size 1.27 1.27)))))'
        )

    pin_lines = []
    for i, p in enumerate(left):
        y = half_h - (i + 1) * 2.54
        pin_lines.append(_pin_sexpr(p, -half_w - 5.08, y, 0))
    for i, p in enumerate(right):
        y = half_h - (i + 1) * 2.54
        pin_lines.append(_pin_sexpr(p, half_w + 5.08, y, 180))

    return "\n".join([
        '(kicad_symbol_lib (version 20231120) (generator "xirang")',
        f'  (symbol "{sym}" (in_bom yes) (on_board yes)',
        '    (property "Reference" "U" (at 0 2.54 0) (effects (font (size 1.27 1.27))))',
        f'    (property "Value" "{sym}" (at 0 -2.54 0) (effects (font (size 1.27 1.27))))',
        f'    (property "Description" "Pinout: {source}" (at 0 -5.08 0) (effects (font (size 1.27 1.27)) hide))',
        f'    (symbol "{sym}_1_1"',
        f'      (rectangle (start {-half_w:.2f} {half_h:.2f}) (end {half_w:.2f} {-half_h:.2f})'
        ' (stroke (width 0.254) (type default)) (fill (type background)))',
        *pin_lines,
        '    )',
        '  )',
        ')',
        '',
    ])


@target(name="pads", ext=".csv", desc="ECOS soc-design-workbench 焊盘需求 CSV")
def to_pads(ctx: Ctx) -> str:
    pins, _ = pinout_of(ctx)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["ip_name", "net_name", "direction", "pad_cell", "note"])
    for p in pins:
        w.writerow([p["ip"], p["net"], p["direction"], p["pad_cell"], p["note"]])
    return buf.getvalue()


@target(name="hwinfo", ext=".json", desc="完整硬件情况、地址图、引脚表与物料清单（SBOM）")
def to_hwinfo(ctx: Ctx) -> str:
    pins, pin_src = pinout_of(ctx)
    devs = devices(ctx)
    pkg_bom = []
    for name in sorted({i.of for _, i in ctx.res.walk()} | {ctx.res.top}):
        pk = ctx.pkgs.get(name)
        if pk is None:
            continue
        ident = pk.ip.get("identity") or {}
        corner = (pk.ip.get("area") or {}).get("corner") or {}
        pkg_bom.append({
            "name": pk.name,
            "version": pk.ip.get("version"),
            "kind": pk.ip.get("kind"),
            "maturity": ident.get("maturity"),
            "license": ident.get("license", "MIT OR Apache-2.0 OR MulanPSL-2.0"),
            "gen_digest": corner.get("gen_digest"),
            "pdk": corner.get("pdk"),
        })
    doc = {
        "schema": "xirang-hwinfo/1",
        "resolved": to_doc(ctx.res),
        "address_map": [
            {"name": d.name, "of": d.of, "space": d.space, "addr": d.addr, "size": d.size,
             **({"bar": d.bar} if d.bar is not None else {}),
             **({"bdf": d.bdf} if d.bdf else {})}
            for d in devs if d.addr is not None
        ],
        "address_spaces": sorted({d.space for d in devs if d.addr is not None}),
        "pin_profiles": {d.name: list(d.pin_modes) for d in devs if d.pin_modes},
        "pinout": {"source": pin_src, "pins": pins},
        "sbom": pkg_bom,
    }
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


@target(name="skill", ext=".md", desc="面向外部智能体的精简硬件接口与构建 Skill")
def to_skill(ctx: Ctx) -> str:
    devs = devices(ctx)
    L = [
        f"# {ctx.res.top} Hardware Skill",
        "",
        f"- Bus: `{ctx.res.bus}`",
        f"- Total Area: `{ctx.res.area_um2:,.2f} um2`",
        "",
        "## Instances & Address Map",
        "",
        "| Instance | Package | Base Addr | Size |",
        "| :--: | :--: | :--: | :--: |",
    ]
    for d in devs:
        addr = f"`{d.addr:#010x}`" if d.addr is not None else "-"
        size = f"`{d.size:#x}`" if d.size else "-"
        L.append(f"| `{d.name}` | `{d.of}` | {addr} | {size} |")
    L += [
        "",
        "## Common Commands",
        "",
        f"- `ran config {ctx.res.top} --json`",
        f"- `ran build {ctx.res.top} --plan`",
        f"- `ran export {ctx.res.top} -f hwinfo`",
        "",
    ]
    return "\n".join(L)
def pinout_freeze(ctx: Ctx, out_path: pathlib.Path | None = None) -> dict[str, str]:
    """冻结当前生效引脚分配为 {net: pin} 映射并可选写入 pinout.yaml。"""
    import yaml as _yaml
    rows, _ = pinout_of(ctx)
    mapping = {r["net"]: str(r["pin"]) for r in rows}
    if out_path is not None:
        out_path.write_text(_yaml.safe_dump(mapping, sort_keys=False), encoding="utf-8", newline="\n")
    return mapping


@target(name="kicad-sch", ext=".kicad_sch", desc="KiCad 8+ 板级参考原理图（含芯片符号与电源去耦骨架）")
def to_kicad_sch(ctx: Ctx) -> str:
    rows, src = pinout_of(ctx)
    top = ctx.res.top
    pins_sexp = "\n".join(
        f'    (pin "{r["pin"]}" (uuid "00000000-0000-0000-0000-{idx:012d}"))'
        for idx, r in enumerate(rows, 1)
    )
    return f"""(kicad_sch
  (version 20231120)
  (generator "xirang")
  (paper "A4")
  (title_block
    (title "{top} Reference Schematic")
    (comment 1 "Pinout: {src}")
  )
  (symbol (lib_id "{top}:{top}") (at 100 100 0)
    (property "Reference" "U1" (at 100 80 0))
    (property "Value" "{top}" (at 100 120 0))
{pins_sexp}
  )
)
"""
