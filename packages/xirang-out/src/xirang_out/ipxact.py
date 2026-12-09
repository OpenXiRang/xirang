"""导出 IP-XACT（IEEE 1685-2022 默认 + IEEE 1685-2014 兼容）：完整 Component 与 Design。"""
import xml.etree.ElementTree as ET

from .regview import read
from .target import Ctx, target

NS_2022 = "http://www.accellera.org/XMLSchema/IPXACT/1685-2022"
NS_2014 = "http://www.accellera.org/XMLSchema/IPXACT/1685-2014"
ACCESS = {"rw": "read-write", "r": "read-only", "w": "write-only"}
MWV = {"woclr": "oneToClear", "woset": "oneToSet", "wot": "oneToToggle",
       "wzs": "zeroToSet", "wzc": "zeroToClear"}


def _e(parent, ns: str, tag: str, text=None):
    x = ET.SubElement(parent, f"{{{ns}}}{tag}")
    if text is not None:
        x.text = str(text)
    return x


def _field(parent, ns: str, f: dict, enums_map: dict) -> None:
    x = _e(parent, ns, "field")
    _e(x, ns, "name", f["name"])
    _e(x, ns, "bitOffset", f["lo"])
    if f.get("reset") is not None:
        r = _e(x, ns, "resets")
        rr = _e(r, ns, "reset")
        _e(rr, ns, "value", f"'h{int(f['reset']):X}")
    _e(x, ns, "bitWidth", f["w"])
    if f.get("vol"):
        _e(x, ns, "volatile", "true")
    _e(x, ns, "access", ACCESS.get(f["sw"], "read-write"))
    ow = f.get("onwrite") or ("woclr" if f.get("woclr") else None)
    if ow in MWV:
        _e(x, ns, "modifiedWriteValue", MWV[ow])
    if f.get("onread") == "rclr":
        _e(x, ns, "readAction", "clear")
    elif f.get("onread") == "rset":
        _e(x, ns, "readAction", "set")
    if f.get("legal"):
        wvc = _e(x, ns, "writeValueConstraint")
        for item in f["legal"]:
            if isinstance(item, int):
                ev = _e(wvc, ns, "writeAsRead") if False else None
                _e(wvc, ns, "minimum", item)
                _e(wvc, ns, "maximum", item)
            elif isinstance(item, (tuple, list)) and len(item) >= 2:
                _e(wvc, ns, "minimum", item[0] if isinstance(item[0], int) else 0)
                _e(wvc, ns, "maximum", item[1] if isinstance(item[1], int) else (1 << f["w"]) - 1)
    enc = f.get("encode")
    if isinstance(enc, str):
        enc = enums_map.get(enc)
    if isinstance(enc, dict) and enc:
        evs = _e(x, ns, "enumeratedValues")
        for ek, ev in enc.items():
            eitem = _e(evs, ns, "enumeratedValue")
            _e(eitem, ns, "name", ek)
            _e(eitem, ns, "value", int(ev))


def _block(parent, ns: str, name: str, base: int, head: dict, regs) -> None:
    b = _e(parent, ns, "addressBlock")
    _e(b, ns, "name", name)
    _e(b, ns, "baseAddress", f"'h{base:X}")
    _e(b, ns, "range", f"'h{head.get('size') or (1 << head.get('aw', 8)):X}")
    _e(b, ns, "width", head.get("dw", 32))
    _e(b, ns, "usage", "register")
    enums_map = head.get("enums") or {}
    for r in regs:
        x = _e(b, ns, "register")
        _e(x, ns, "name", r.name)
        if r.desc:
            _e(x, ns, "description", r.desc)
        if r.arr:
            _e(x, ns, "dim", int(r.arr["count"]))
        _e(x, ns, "addressOffset", f"'h{r.offset:X}")
        _e(x, ns, "size", r.width)
        for f in r.fields:
            _field(x, ns, f, enums_map)
    for m in head.get("mems") or []:
        mb = _e(parent, ns, "addressBlock")
        _e(mb, ns, "name", m["name"])
        _e(mb, ns, "baseAddress", f"'h{int(str(m.get('offset', 0)), 0):X}")
        _e(mb, ns, "range", f"'h{int(m.get('depth', 1)) * (int(m.get('width', 32)) // 8):X}")
        _e(mb, ns, "width", int(m.get("width", 32)))
        _e(mb, ns, "usage", "memory")


def _render_ipxact(ctx: Ctx, ns: str) -> str:
    ET.register_namespace("ipxact", ns)
    top = ctx.pkgs[ctx.res.top]
    root = ET.Element(f"{{{ns}}}component")
    _e(root, ns, "vendor", "openxirang")
    _e(root, ns, "library", (top.ip.get("identity") or {}).get("category") or "ip")
    _e(root, ns, "name", ctx.res.top)
    _e(root, ns, "version", top.ip.get("version", "0.1.0"))

    # busInterfaces: clock, reset, primary bus, irqs
    bis = _e(root, ns, "busInterfaces")
    for bname, vlnv_name, dir_str in (
        ("clk", "clock_rtl", "in"),
        ("rst_n", "reset_rtl", "in"),
    ):
        bi = _e(bis, ns, "busInterface")
        _e(bi, ns, "name", bname)
        bt = _e(bi, ns, "busType")
        bt.set("vendor", "accellera.org")
        bt.set("library", "busdef")
        bt.set("name", vlnv_name.replace("_rtl", ""))
        bt.set("version", "1.0")
    if ctx.res.bus not in ("none", "neutral"):
        bi = _e(bis, ns, "busInterface")
        _e(bi, ns, "name", "bus")
        bt = _e(bi, ns, "busType")
        bt.set("vendor", "amba.com" if "apb" in ctx.res.bus or "axi" in ctx.res.bus else "openxirang")
        bt.set("library", "AMBA4" if "apb" in ctx.res.bus or "axi" in ctx.res.bus else "bus")
        bt.set("name", ctx.res.bus.upper())
        bt.set("version", "r0p0_0")
        slv = _e(bi, ns, "slave")
        mmr = _e(slv, ns, "memoryMapRef")
        mmr.set("memoryMapRef", "regs")

    # memoryMaps
    maps = _e(root, ns, "memoryMaps")
    mm = _e(maps, ns, "memoryMap")
    _e(mm, ns, "name", "regs")
    n = 0
    insts = list(ctx.res.walk())
    for _, i in insts:
        p = ctx.pkgs.get(i.of)
        if p is None:
            continue
        regs, head = read(p, {k: v.value for k, v in i.values.items()})
        if regs or head.get("mems"):
            _block(mm, ns, i.name, i.addr if i.addr is not None else head.get("base", 0), head, regs)
            n += 1
    if n == 0:
        regs, head = read(top, {})
        if regs or head.get("mems"):
            _block(mm, ns, ctx.res.top, head.get("base", 0), head, regs)
    _e(mm, ns, "addressUnitBits", 8)

    # model/views/ports
    mdl = _e(root, ns, "model")
    views = _e(mdl, ns, "views")
    vw = _e(views, ns, "view")
    _e(vw, ns, "name", "rtl")
    ports = _e(mdl, ns, "ports")
    for pname, pdir in (("clk", "in"), ("rst_n", "in")):
        pt = _e(ports, ns, "port")
        _e(pt, ns, "name", pname)
        w = _e(pt, ns, "wire")
        _e(w, ns, "direction", pdir)

    # fileSets
    fss = _e(root, ns, "fileSets")
    fs = _e(fss, ns, "fileSet")
    _e(fs, ns, "name", "rtl_files")
    for f in sorted((top.root / "hwsrc").glob("*")) if (top.root / "hwsrc").is_dir() else []:
        if f.is_file():
            fe = _e(fs, ns, "file")
            _e(fe, ns, "name", f"hwsrc/{f.name}")
            _e(fe, ns, "fileType", "bluespecSource" if f.suffix in (".bsv", ".bs") else "systemVerilogSource")

    # parameters
    knobs = top.knobs()
    if knobs:
        params = _e(root, ns, "parameters")
        for kn, ks in knobs.items():
            pe = _e(params, ns, "parameter")
            _e(pe, ns, "name", kn)
            _e(pe, ns, "value", str(ks.get("default", 0)))

    # assembly design block when >1 instances
    if len(insts) > 1 or (insts and insts[0][1].of != ctx.res.top):
        des = _e(root, ns, "design")
        _e(des, ns, "vendor", "openxirang")
        _e(des, ns, "library", "soc")
        _e(des, ns, "name", f"{ctx.res.top}_design")
        _e(des, ns, "version", top.ip.get("version", "0.1.0"))
        cis = _e(des, ns, "componentInstances")
        for _, inst in insts:
            ci = _e(cis, ns, "componentInstance")
            _e(ci, ns, "instanceName", inst.name)
            cref = _e(ci, ns, "componentRef")
            cref.set("vendor", "openxirang")
            cref.set("library", "ip")
            cref.set("name", inst.of)
            cref.set("version", ctx.pkgs[inst.of].ip.get("version", "0.1.0") if inst.of in ctx.pkgs else "0.1.0")

    ET.indent(root, space="  ")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            + ET.tostring(root, encoding="unicode") + "\n")


@target(name="ipxact", ext=".xml", desc="IP-XACT (IEEE 1685-2022) 全组件与设计视图",
        needs=("regmap",))
def to_ipxact(ctx: Ctx) -> str:
    return _render_ipxact(ctx, NS_2022)


@target(name="ipxact-2014", ext=".xml", desc="IP-XACT (IEEE 1685-2014) 存量 EDA 兼容视图",
        needs=("regmap",))
def to_ipxact_2014(ctx: Ctx) -> str:
    return _render_ipxact(ctx, NS_2014)
