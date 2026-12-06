"""导出 SystemRDL 2.0。

全面对齐 SystemRDL 2.0 语义：`enum`、寄存器数组 `[N] @ off += stride`、`alias`、
`external mem`、`onwrite`（`woclr`/`woset`/`wot`/`wzs`/`wzc`）、`stickybit`、
`singlepulse`、`hwclr`、`swwe`/`swwel` 及自定义 `xr_legal`。
"""
import json

from .regview import read
from .target import Ctx, target

HEAD = """// 由 xirang 生成，勿手改。导的是已解出的那一份配置：
// 关掉的特性在这里按构造不存在，参数已经取值。

property xr_legal { type = string; component = field; };
"""

KEYWORDS = frozenset("""
abstract accesswidth activehigh activelow addressing addrmap alias alignment all
anded arbiter async bigendian bothedge bridge clock compact component componentwidth
constraint counter cpuif_reset default desc encode enum errextbus external false
field field_reset fullalign halt haltenable haltmask hdl_path hdl_path_gate
hdl_path_gate_slice hdl_path_slice hw hwclr hwenable hwmask hwset incr incrsaturate
incrthreshold incrvalue incrwidth internal intr level littleendian lsb0 mask mem
msb0 na name negedge next nonsticky number onread onwrite ored overflow posedge
precedence property r ref reg regalign regfile regwidth reset resetsignal rclr rset
rsvdset rsvdsetX rw rw1 saturate shared sharedextbus signal signalwidth singlepulse
sticky stickybit string struct sw swacc swmod swwe swwel sync threshold true
underflow we wel woclr woset wot wr wzc wzs wzt xored
""".split())


def _id(name: str) -> str:
    return "\\" + name if name in KEYWORDS else name


SW = {"rw": "rw", "r": "r", "w": "w"}
HW = {"rw": "rw", "r": "r", "w": "w", "na": "na"}


def _q(x: str) -> str:
    return x.replace("\\", "\\\\").replace('"', '\\"')


def _field(f: dict, enums_map: dict) -> str:
    p = [f"sw = {SW.get(f['sw'], 'rw')};", f"hw = {HW.get(f['hw'], 'na')};"]
    ow = f.get("onwrite") or ("woclr" if f.get("woclr") else None)
    if ow:
        p.append(f"onwrite = {ow};")
    if f.get("onread") in ("rclr", "rset"):
        p.append(f"onread = {f['onread']};")
    if f.get("swmod"):
        p.append("swmod = true;")
    if f.get("swacc"):
        p.append("swacc = true;")
    if f.get("hwset"):
        p.append("hwset = true;")
    if f.get("hwclr"):
        p.append("hwclr = true;")
    if f.get("stickybit"):
        p.append("stickybit = true;")
    if f.get("singlepulse"):
        p.append("singlepulse = true;")
    if f.get("counter"):
        p.append("counter = true;")
    if f.get("swwe"):
        p.append(f"swwe = {_id(str(f['swwe']))};")
    if f.get("swwel"):
        p.append(f"swwel = {_id(str(f['swwel']))};")
    enc = f.get("encode")
    if isinstance(enc, str) and enc in enums_map:
        p.append(f"encode = {_id(enc)};")
    if f.get("legal"):
        p.append(f'xr_legal = "{_q(json.dumps(f["legal"], separators=(",", ":")))}";')
    body = " ".join(p)
    rst = f" = {int(f['reset'])}" if f.get("reset") is not None else ""
    return f"field {{ {body} }} {_id(f['name'])}[{f['hi']}:{f['lo']}]{rst};"


def _regs(regs, head: dict | None = None) -> list[str]:
    head = head or {}
    L = []
    enums_map = head.get("enums") or {}
    for ename, emap in enums_map.items():
        L.append(f"  enum {_id(ename)} {{")
        for k, v in emap.items():
            L.append(f"    {_id(str(k))} = {int(v)};")
        L.append("  };")
    for r in regs:
        alias_pfx = f"alias {_id(r.alias)} " if r.alias else ""
        L.append(f"  {alias_pfx}reg {{")
        if r.desc:
            L.append(f'    desc = "{_q(r.desc)}";')
        L.append(f"    regwidth = {r.width};")
        for f in r.fields:
            L.append("    " + _field(f, enums_map))
        if r.arr:
            cnt = int(r.arr["count"])
            stride = int(str(r.arr["stride"]), 0)
            L.append(f"  }} {_id(r.name)}[{cnt}] @ {r.offset:#x} += {stride:#x};")
        else:
            L.append(f"  }} {_id(r.name)} @ {r.offset:#x};")
    for m in head.get("mems") or []:
        moff = int(str(m.get("offset", 0)), 0)
        depth = int(m.get("depth", 1))
        width = int(m.get("width", 32))
        sw = SW.get(m.get("sw", "rw"), "rw")
        L += [
            "  external mem {",
            f"    mementries = {depth};",
            f"    memwidth = {width};",
            f"    sw = {sw};",
            f"  }} {_id(m['name'])} @ {moff:#x};",
        ]
    return L


def _one(name: str, pkg, knobs: dict, disp: str) -> list[str]:
    regs, head = read(pkg, knobs)
    if not regs and not head.get("mems"):
        return []
    L = [f"addrmap {_id(name)} {{"]
    if disp:
        L.append(f'  name = "{_q(disp)}";')
    if head.get("size"):
        L.append(f"  // size {head['size']:#x}")
    L += _regs(regs, head)
    L.append("};")
    return L


@target(name="rdl", ext=".rdl", desc="SystemRDL 2.0，PeakRDL 全家的输入",
        needs=("regmap",))
def to_rdl(ctx: Ctx) -> str:
    L = [HEAD]
    tops = []
    insts = [i for _, i in ctx.res.walk()]
    solo = len(insts) == 1 and insts[0].of == ctx.res.top
    for i in insts:
        p = ctx.pkgs.get(i.of)
        if p is None:
            continue
        knobs = {k: v.value for k, v in i.values.items()}
        disp = (p.ip.get("identity") or {}).get("display_name", i.of)
        tname = i.name if solo else f"{i.name}_t"
        one = _one(tname, p, knobs, disp)
        if one:
            L += one + [""]
            tops.append((i.name, i.addr))
    if solo and tops:
        return "\n".join(L).rstrip() + "\n"

    top = ctx.pkgs[ctx.res.top]
    if not tops:
        one = _one(ctx.res.top.replace("-", "_"), top, {},
                   (top.ip.get("identity") or {}).get("display_name", ctx.res.top))
        return "\n".join(L + one) + "\n"

    L.append(f"addrmap {ctx.res.top.replace('-', '_')} {{")
    for name, addr in tops:
        at = f" @ {addr:#x}" if addr is not None else ""
        L.append(f"  {_id(name)}_t {_id(name)}{at};")
    L.append("};")
    return "\n".join(L) + "\n"
