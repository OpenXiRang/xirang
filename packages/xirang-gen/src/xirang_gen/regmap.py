"""regmap.yaml -> BSV 寄存器组 + C 头。

规范见 OpenXiRang/xrspec 的 regmap.md。语义内核沿用 SystemRDL 2.0，属性名原样不改。
本版覆盖 gpio 竖切用得到的子集：sw · hw · onwrite(woclr) · hwset · stickybit · reset。

对拍结论（V1）：生成件与手写件时序结构 20/20 逐位一致，行为 5 配置 × 2 万拍零失配。
"""
import pathlib
import re

from xirang_core.manifest import Bad, Pkg

# 改动会改变生成的逻辑，从而让已回填的面积失效。改生成逻辑就要进版本。
GEN_VERSION = "0.4"   # 仅供人读；失效判定看生成产物的摘要，不看这个

# BSV 与 Verilog 的保留字。寄存器或字段叫这些名字，会一路生成到编译才炸，
# 而且报的是语法错、指不回 regmap.yaml。在生成时就拦住。
RESERVED = {
    "time", "reg", "wire", "input", "output", "inout", "module", "endmodule",
    "begin", "end", "if", "else", "case", "endcase", "default", "function",
    "endfunction", "interface", "endinterface", "method", "rule", "endrule",
    "return", "let", "match", "action", "endaction", "package", "endpackage",
    "type", "typedef", "struct", "enum", "union", "provisos", "instance",
    "parameter", "assign", "always", "posedge", "negedge", "initial", "and",
    "or", "not", "xor", "nand", "nor", "buf", "real", "integer", "signed",
    "bit", "logic", "int", "void", "clock", "reset", "port", "for", "while",
}

SW = {"rw", "r", "w"}
HW = {"rw", "r", "w", "na"}
# 字段允许的键。不在表里的一律报错——静默忽略过三次，每次都生成出默默错了的硬件。
ONWRITE = {"woclr", "woset", "wot", "wzs", "wzc"}
FIELD_KEYS = {"name", "bits", "width", "desc", "sw", "hw", "onwrite", "onread",
              "hwset", "hwclr", "stickybit", "singlepulse", "counter", "swwe", "swwel",
              "encode", "reset", "feature", "volatile", "swacc",
              "swmod", "wrdata", "hweach", "legal"}
# 读带副作用。硬件自旋锁只能这么做：取锁必须与读回同一拍完成，
# 拆成「读一次再写一次」就有窗口，两个核会同时拿到锁。
ONREAD = {"rset", "rclr"}
REG_KEYS = {"name", "offset", "desc", "feature", "fields", "alias", "array", "width", "atomic"}
ATOMIC = {"latch-on-low"}


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _width(w, params: list[str]) -> str:
    """位宽 -> BSV 类型实参。裸参数名保持符号化，让 bsc 去参数化。"""
    if isinstance(w, int):
        return str(w)
    w = str(w).strip()
    if w in params or w.isdigit():
        return w
    raise Bad(f"位宽 {w!r} 既不是整数也不是已声明的参数；本版不支持表达式")


def _bits(f, params):
    """返回 (hi, lo, 宽度表达式)。单字段可用 width，多字段用 bits。"""
    if "bits" in f:
        hi, _, lo = str(f["bits"]).partition(":")
        hi, lo = int(hi), int(lo)
        return hi, lo, str(hi - lo + 1)
    w = _width(f.get("width", 32), params)
    return None, 0, w


# 合法区间的一端：整数，或参数名，或「参数 ± 整数」（pinmux 的 sel 上界是 funcs - 1）
_BOUND = re.compile(r"\s*([A-Za-z_]\w*)\s*(?:([+-])\s*(\d+))?\s*")


def _bound(v, params: list[str], where: str):
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    m = _BOUND.fullmatch(str(v))
    if not m or m[1] not in params:
        raise Bad(f"{where}: legal 的界 {v!r} 只能是整数、参数名或「参数 ± 整数」")
    return (m[1], int(m[3] or 0) * (-1 if m[2] == "-" else 1))


def _legal(f, params: list[str], where: str):
    """legal 列表 -> [(lo, hi, feature)]。整数是单点，{min, max} 是闭区间。"""
    lg = f.get("legal")
    if lg is None:
        return None
    if not isinstance(lg, list) or not lg:
        raise Bad(f"{where}: legal 是非空列表，元素是整数或 {{min, max}}")
    out = []
    for e in lg:
        if isinstance(e, int) and not isinstance(e, bool):
            out.append((e, e, None))
            continue
        if not isinstance(e, dict):
            raise Bad(f"{where}: legal 的元素 {e!r} 既不是整数也不是 {{min, max}}")
        unknown = set(e) - {"min", "max", "feature"}
        if unknown:
            raise Bad(f"{where}: legal 区间里不认识的键 {sorted(unknown)}")
        if "min" not in e or "max" not in e:
            raise Bad(f"{where}: legal 区间要同时写 min 与 max")
        lo, hi = _bound(e["min"], params, where), _bound(e["max"], params, where)
        if isinstance(lo, int) and isinstance(hi, int) and lo > hi:
            raise Bad(f"{where}: legal 区间 min {lo} 大于 max {hi}")
        out.append((lo, hi, _feat(e.get("feature"), where)))
    return out


def _feat(v, where: str):
    """特性引用：布尔写名字，档位写 {名字: [档...]}。归一成 (名字, 档位或 None)。"""
    if v is None:
        return None
    if isinstance(v, str):
        return (v, None)
    if isinstance(v, dict) and len(v) == 1:
        (nm, vs), = v.items()
        if (isinstance(vs, list) and vs
                and all(isinstance(x, int) and not isinstance(x, bool) for x in vs)):
            return (nm, tuple(vs))
    raise Bad(f"{where}: feature 写特性名，或 {{名字: [档位...]}}")


def feat_on(ref, val) -> bool:
    """档位落在集合里，或布尔为真。"""
    _, vs = ref
    return (val in vs) if vs else bool(val)


def feat_gate(ref, params=()) -> str:
    """门控的 BSV 布尔式。param 是数值类型参数，feature 是 cfg 里的值。"""
    nm, vs = ref
    if vs is None:
        return f"cfg.{nm}"
    base = f"valueOf({nm})" if nm in params else f"cfg.{nm}"
    return "(" + " || ".join(f"{base} == {v}" for v in vs) + ")"


def legal_at(lg, v: int, on) -> bool:
    """具体值合不合法。on(特性名) 说那个特性开没开；界须已是整数。"""
    return any(lo <= v <= hi for lo, hi, ft in lg
               if ft is None or feat_on(ft, on(ft[0])))


def _legal_bsv(f, params=()) -> str:
    """legal -> 以 v 为自变量的 BSV 布尔式。参数界留给 bsc 展开。"""
    def b(x):
        if isinstance(x, int):
            return str(x)
        k, d = x
        off = f" + {d}" if d > 0 else f" - {-d}" if d < 0 else ""
        return f"fromInteger(valueOf({k}){off})"
    top = (1 << int(f["w"])) - 1 if str(f["w"]).isdigit() else None
    terms = []
    for lo, hi, ft in f["legal"]:
        if lo == hi:
            t = f"v == {b(lo)}"
        else:
            t = " && ".join(([f"v >= {b(lo)}"] if lo != 0 else [])
                            + ([f"v <= {b(hi)}"] if hi != top else [])) or "True"
        terms.append(f"({feat_gate(ft, params)} && ({t}))" if ft else f"({t})")
    return " || ".join(terms)


def _rows(spec: dict, params: list[str], dw: int = 32) -> list[dict]:
    out = []
    seen: dict[int, str] = {}
    raw_regs = list(spec.get("regs", []) or [])
    for rf in spec.get("regfiles", []) or []:
        rf_base = int(str(rf.get("offset", 0)), 0)
        rf_cnt = int(rf.get("count", 1))
        rf_stride = int(str(rf.get("stride", 0)), 0)
        for idx in range(rf_cnt):
            sfx = f"_{idx}" if rf_cnt > 1 else ""
            for sub in rf.get("regs", []) or []:
                raw_regs.append({**sub, "name": f"{rf['name']}{sfx}_{sub['name']}",
                                 "offset": rf_base + idx * rf_stride + int(str(sub["offset"]), 0)})
    for r in raw_regs:
        if "offset" not in r:
            raise Bad(f"寄存器 {r.get('name')} 缺 offset"
                      f"（注意 YAML 1.1 里 off 是布尔字面量，字段名是 offset）")
        off = int(str(r["offset"]), 0)
        if off in seen:
            raise Bad(f"偏移 {off:#x} 被 {seen[off]} 与 {r['name']} 同时占用")
        seen[off] = r["name"]
        if r.get("name") in RESERVED:
            raise Bad(f"寄存器名 {r['name']!r} 是 BSV/Verilog 保留字，换一个"
                      f"（生成出来会是语法错，且指不回 regmap.yaml）")
        unknown = set(r) - REG_KEYS
        if unknown:
            raise Bad(f"{r['name']}: 不认识的寄存器键 {sorted(unknown)}"
                      f"（允许 {sorted(REG_KEYS)}）")
        fs = r.get("fields") or []
        if not fs:
            raise Bad(f"{r['name']}: 没有字段")
        arr = r.get("array")
        if arr is not None:
            unknown = set(arr) - {"count", "stride"}
            if unknown:
                raise Bad(f"{r['name']}: array 里不认识的键 {sorted(unknown)}")
            for k in ("count", "stride"):
                if k not in arr:
                    raise Bad(f"{r['name']}: array 缺 {k}")
        rw = r.get("width")
        if rw is not None and int(rw) not in (dw, dw * 2):
            raise Bad(f"{r['name']}: 本版寄存器宽度只支持 {dw} 或 {dw*2} 位，收到 {rw}")
        if r.get("atomic") and r["atomic"] not in ATOMIC:
            raise Bad(f"{r['name']}: atomic 只支持 {sorted(ATOMIC)}")
        if r.get("atomic") and int(rw or dw) <= dw:
            raise Bad(f"{r['name']}: 不比总线宽的寄存器不需要 atomic")
        multi = len(fs) > 1
        if multi and any("bits" not in f for f in fs):
            raise Bad(f"{r['name']}: 多字段时每个字段都要写 bits")
        span = []
        flds = []
        for f in fs:
            if f.get("name") in RESERVED:
                raise Bad(f"{r['name']}.{f['name']}: 字段名是 BSV/Verilog 保留字，换一个")
            unknown = set(f) - FIELD_KEYS
            if unknown:
                raise Bad(f"{r['name']}.{f.get('name')}: 不认识的字段键 {sorted(unknown)}"
                          f"（允许 {sorted(FIELD_KEYS)}）")
            if f.get("volatile") and f.get("reset") is not None:
                raise Bad(f"{r['name']}.{f['name']}: volatile 字段没有存储，不该给 reset")
            if f.get("volatile") and f.get("hw", "na") not in ("w", "rw"):
                raise Bad(f"{r['name']}.{f['name']}: volatile 字段的值来自硬件，hw 须是 w 或 rw")
            if f.get("sw", "rw") not in SW:
                raise Bad(f"{r['name']}.{f['name']}: sw={f.get('sw')} 不在 {sorted(SW)}")
            if f.get("hw", "na") not in HW:
                raise Bad(f"{r['name']}.{f['name']}: hw={f.get('hw')} 不在 {sorted(HW)}")
            if f.get("onwrite") is not None and f["onwrite"] not in ONWRITE:
                raise Bad(f"{r['name']}.{f['name']}: onwrite 只支持 {sorted(ONWRITE)}")
            if f.get("onread") is not None and f["onread"] not in ONREAD:
                raise Bad(f"{r['name']}.{f['name']}: onread 只支持 {sorted(ONREAD)}")
            if f.get("hwset") and f.get("hw", "na") in ("w", "rw"):
                raise Bad(f"{r['name']}.{f['name']}: hwset 与 hw=w/rw 抢同一个写端口，二选一")
            if f.get("hwset") and r.get("array"):
                raise Bad(f"{r['name']}.{f['name']}: 数组字段本版不生成 _set，hwset 用不了")
            if f.get("wrdata") and not f.get("swmod"):
                raise Bad(f"{r['name']}.{f['name']}: wrdata 要跟 swmod 一起用——取写进来的值，总得先知道这一拍有没有写")
            if f.get("wrdata") and f.get("sw") not in ("rw", "w"):
                raise Bad(f"{r['name']}.{f['name']}: 软件写不进来的字段谈不上 wrdata")
            if f.get("onread") and f.get("volatile"):
                raise Bad(f"{r['name']}.{f['name']}: volatile 字段没有存储，"
                          f"读它不可能有副作用")
            hi, lo, w = _bits(f, params)
            where = f"{r['name']}.{f['name']}"
            lg = _legal(f, params, where)
            if lg is not None:
                if f.get("sw", "rw") not in ("rw", "w"):
                    raise Bad(f"{where}: 软件写不进来的字段谈不上 legal")
                if f.get("volatile") or f.get("onwrite") or f.get("onread") or f.get("hwset"):
                    raise Bad(f"{where}: legal 管的是软件写进存储的值，"
                              f"不与 volatile、onwrite、onread、hwset 同用")
                if rw is not None and int(rw) > dw:
                    raise Bad(f"{where}: 比总线宽的寄存器分两半写，本版不支持 legal")
                if f.get("reset") is None:
                    raise Bad(f"{where}: legal 字段必须给 reset——没有复位，"
                              f"上电那一刻读出来的就可能不合法")
                if w.isdigit():
                    top = (1 << int(w)) - 1
                    for x0, x1, _ in lg:
                        for b in (x0, x1):
                            if isinstance(b, int) and not 0 <= b <= top:
                                raise Bad(f"{where}: legal 的界 {b} 放不进 {w} 位")
                    base = [x for x in lg if x[2] is None]
                    if (all(isinstance(x0, int) and isinstance(x1, int) for x0, x1, _ in base)
                            and not legal_at(base, int(f["reset"]) & top, lambda _: False)):
                        raise Bad(f"{where}: 复位值 {f['reset']} 不在不依赖特性的合法值里")
            if multi:
                for a, b, nm in span:
                    if not (hi < a or lo > b):
                        raise Bad(f"{r['name']}: 字段 {f['name']} 与 {nm} 位域重叠")
                span.append((hi, lo, f["name"]))
            flds.append({
                "name": f["name"], "hi": hi, "lo": lo, "w": w,
                "sw": f.get("sw", "rw"), "hw": f.get("hw", "na"),
                "woclr": f.get("onwrite") == "woclr", "onwrite": f.get("onwrite"),
                "hwclr": bool(f.get("hwclr")), "stickybit": bool(f.get("stickybit")),
                "singlepulse": bool(f.get("singlepulse")), "counter": bool(f.get("counter")),
                "swwe": f.get("swwe"), "swwel": f.get("swwel"), "encode": f.get("encode"),
                "hwset": bool(f.get("hwset")), "reset": f.get("reset"),
                "feat": _feat(f.get("feature") or r.get("feature"), r["name"]),
                "vol": bool(f.get("volatile")),
                "swacc": bool(f.get("swacc")), "swmod": bool(f.get("swmod")),
                "wrdata": bool(f.get("wrdata")),
                "hweach": bool(f.get("hweach")),
                "onread": f.get("onread"),
                "legal": lg,
            })
        # 单字段而位域不从第 0 位起（hart 的 mepc 占 31:2），读写得按位域切，走多字段那条路；
        # 信号名仍按 multi 起，单个 val 字段照旧叫寄存器名
        shaped = multi or str(flds[0]["lo"]) != "0"
        if shaped and not multi and flds[0]["onread"]:
            raise Bad(f"{r['name']}: 位域不从第 0 位起的单字段本版不支持 onread")
        out.append({"name": r["name"], "offset": off, "desc": r.get("desc", ""),
                    "feat": _feat(r.get("feature"), r["name"]), "multi": multi, "shaped": shaped, "fields": flds,
                    "arr": arr, "rw": int(rw) if rw else dw,
                    "atomic": r.get("atomic"), "alias": r.get("alias")})

    # 别名寄存器：同一份存储的第二个地址，只露列出来的那几个字段。
    # sstatus 就是 mstatus 的掩码视图——它不该有自己的存储，否则两个地址
    # 各写各的，软件看到的是两份互不相干的状态。
    by = {x["name"]: x for x in out}
    for x in out:
        if not x["alias"]:
            continue
        tgt = by.get(x["alias"])
        if tgt is None:
            raise Bad(f"{x['name']} 的 alias 指向不存在的 {x['alias']}")
        if tgt["alias"]:
            raise Bad(f"{x['name']} 的 alias 指向另一个别名 {tgt['name']}")
        if x["arr"] or tgt["arr"]:
            raise Bad(f"{x['name']}: 本版的别名只支持标量寄存器")
        tf = {f["name"]: f for f in tgt["fields"]}
        for f in x["fields"]:
            g = tf.get(f["name"])
            if g is None:
                raise Bad(f"{x['name']}.{f['name']} 在 {tgt['name']} 里没有"
                          f"同名字段——别名只能露目标已有的字段")
            if f["legal"] is not None:
                raise Bad(f"{x['name']}.{f['name']}: legal 写在 {tgt['name']} 上——"
                          f"别名共用目标的存储，也就共用它的合法值")
            if (f["hi"], f["lo"]) != (g["hi"], g["lo"]):
                raise Bad(f"{x['name']}.{f['name']} 的位域与 {tgt['name']} "
                          f"的不一致：{f['hi']}:{f['lo']} vs {g['hi']}:{g['lo']}"
                          f"——同一份存储只能有一个位置")
    return out


def _sig(reg, f) -> str:
    """字段的信号名。单字段且叫 val 时省掉后缀，读起来干净。"""
    if not reg["multi"] and f["name"] == "val":
        return reg["name"]
    return f"{reg['name']}_{f['name']}"


def feat_refs(rs) -> dict[str, tuple | None]:
    """寄存器图引用到的特性 -> 档位（布尔特性是 None）。同名两种写法当场报。"""
    seen: dict[str, tuple | None] = {}
    for r in rs:
        for ref in ([r["feat"]] + [f["feat"] for f in r["fields"]]
                    + [ft for f in r["fields"] for _, _, ft in f["legal"] or []]):
            if ref is None:
                continue
            if seen.setdefault(ref[0], ref[1]) != ref[1]:
                raise Bad(f"特性 {ref[0]} 在 regmap.yaml 里两种写法对不上")
    return dict(sorted(seen.items()))


def bsv(pkg: Pkg) -> str:
    spec = pkg.regmap
    ip = spec.get("ip", pkg.name)
    params: list[str] = list(spec.get("params") or [])
    dw_i = int((spec.get("contract") or {}).get("dw", 32))
    rs = _rows(spec, params, dw_i)
    feats = feat_refs(rs)
    cfgf = {f: v for f, v in feats.items() if f not in params}
    tparams = ", ".join(["numeric type aw", "numeric type dw"]
                        + [f"numeric type {p}" for p in params])
    targs = ", ".join(["aw", "dw"] + params)
    C = _cap(ip)
    aw = int((spec.get("contract") or {}).get("aw", 8))
    hexw = (aw + 3) // 4          # 十六进制位数，够写下最大偏移

    for _r in rs:
        if _r["offset"] >= (1 << aw):
            raise Bad(f"{_r['name']} 的 offset {_r['offset']:#x} 放不进 {aw} 位地址")

    def dual(f) -> bool:
        """软硬两侧都会写这个字段吗。是的话要 CReg 定序：端口 0 给规则、端口 1 给总线。

        原来只认 `hwset + woclr` 一种（中断状态）。`rtc` 的计数器逼出了第二种：
        硬件每拍加一、软件又能设时间，两边都写。不定序的话两条路互相要求排在
        对方之前，bsc 判定规则永不触发——而那只是一句告警，仿真里表现为时间不走。
        """
        if f["vol"]:
            return False
        return (f["hwset"] and f["sw"] in ("rw", "w")) or (
            f["hw"] in ("w", "rw") and f["sw"] in ("w", "rw"))

    def port(reg, f, p, ix=""):
        s = _sig(reg, f) + "_r" + ix
        return f"{s}[{p}]" if dual(f) else s

    def setback(reg, f) -> str:
        """`hwset` 字段写回时要把这一拍的置位 OR 回去。

        置位在端口 0、总线在端口 1，于是同一拍里软件的写清排在置位之后，
        这一次事件就被抹掉了——而 `stickybit` 的含义正是「事件不会丢」。
        对调端口能解决，但会把调度绕成环（`dma` 与 `rtc` 当场报 G0095：
        总线方法与规则之间出现经过规则的路径）。改成不动调度的做法：
        置位顺手驱一根线，总线写回时 OR 回来。
        """
        return f" | {_sig(reg, f)}_setw" if f["hwset"] else ""

    L: list[str] = [f"package {C}Regs;", "",
                    "// 由 regmap.yaml 生成，勿手改。改 regmap.yaml 后重新生成。", "",
                    "import RegIf::*;", "import Vector::*;", ""]
    if cfgf:
        L.append("typedef struct {")
        L += [f"  {'Integer' if v else 'Bool'} {f};" for f, v in cfgf.items()]
        L += [f"}} {C}RegsCfg;", ""]

    L.append(f"interface {C}RegsIfc#({tparams});")
    L.append("  interface RegIf#(aw, dw) regs;")
    for reg in rs:
        # 别名没有自己的存储，方法在目标那边已经有了
        if reg["alias"]:
            continue
        for f in reg["fields"]:
            s = _sig(reg, f)
            if reg["arr"]:
                n = reg["arr"]["count"]
                if f["vol"] and f["hw"] in ("w", "rw"):
                    # 没有存储的数组：硬件每拍把整条向量驱动上去
                    L.append(f"  (* always_ready *) method Action {s}_in("
                             f"Vector#({n}, Bit#({f['w']})) v);")
                if f["swacc"]:
                    L += [f"  (* always_ready *) method Bool {s}_rd;"
                          f"   // 软件读过一次",
                          f"  (* always_ready *) method "
                          f"Bit#(TLog#(TAdd#({n}, 1))) {s}_rd_i;   // 读的是哪一个"]
                if f["swmod"]:
                    L += [f"  (* always_ready *) method Bool {s}_wr;"
                          f"   // 软件写过一次",
                          f"  (* always_ready *) method "
                          f"Bit#(TLog#(TAdd#({n}, 1))) {s}_wr_i;   // 写的是哪一个"]
                if f["wrdata"]:
                    L.append(f"  (* always_ready *) method Bit#({f['w']}) {s}_wr_val;   // 写进来的值")
                if f["hw"] in ("r", "rw") and not f["vol"]:
                    L.append(f"  (* always_ready *) method Vector#({n}, Bit#({f['w']})) {s};")
                if f["hw"] in ("w", "rw") and not f["vol"]:
                    # 数组的硬件写默认带下标——**一拍只写得了一个**，因为 Action
                    # 方法在一条规则里只能调一次。这不是设计，是接口形状把 IP 封了顶：
                    # timer 的四路捕获同拍来了两个边沿，编号大的那一路被静默丢掉。
                    #
                    # `hweach` 让每个元素各有写口，同拍写几个都行。按需开启：
                    # 掩码向量每个元素要一个写口，`emac.frame` 那种上千字的缓冲开了
                    # 会长出一片写端口，而它本来就是一拍一字。
                    if f["hweach"]:
                        L.append(f"  (* always_ready *) method Action {s}_in("
                                 f"Vector#({n}, Maybe#(Bit#({f['w']}))) v);")
                    else:
                        L.append(f"  (* always_ready *) method Action {s}_in("
                                 f"Bit#(TLog#(TAdd#({n}, 1))) i, Bit#({f['w']}) v);")
                continue
            if f["hw"] in ("r", "rw") and not f["vol"]:
                L.append(f"  (* always_ready *) method Bit#({f['w']}) {s};")
            if f["hw"] in ("w", "rw"):
                L.append(f"  (* always_ready *) method Action {s}_in(Bit#({f['w']}) v);")
            if f["hwset"]:
                L.append(f"  (* always_ready *) method Action {s}_set(Bit#({f['w']}) v);")
            if f["swacc"]:
                L.append(f"  (* always_ready *) method Bool {s}_rd;   // 软件读过一次")
            if f["swmod"]:
                L.append(f"  (* always_ready *) method Bool {s}_wr;   // 软件写过一次")
            if f["wrdata"]:
                L.append(f"  (* always_ready *) method Bit#({f['w']}) {s}_wr_val;   // 写进来的值")
    L += ["endinterface", ""]

    cfgarg = f"#({C}RegsCfg cfg)" if cfgf else ""
    L.append(f"module mk{C}Regs{cfgarg}({C}RegsIfc#({targs}))")
    prov = ["Mul#(TDiv#(dw, 8), 8, dw)", f"Add#(_a, {aw}, aw)"]
    # zeroExtend 到 dw 的每个位宽都要一条 proviso，字面值也不例外
    widths = sorted({f["w"] for r in rs for f in r["fields"]
                     if r["rw"] <= dw_i},
                    key=lambda w: (w.isdigit(), w))
    for i, w in enumerate(widths):
        prov.append(f"Add#(_w{i}, {w}, dw)")
    if any(r["rw"] > dw_i for r in rs):
        prov.append(f"Add#(_h, {dw_i}, dw)")
    # 数组的读写脉冲要把偏移截成下标，得声明下标放得下
    seen_idx = set()
    for r in rs:
        for fl in r["fields"]:
            if r["arr"] and (fl["swacc"] or fl["swmod"]):
                n = r["arr"]["count"]
                if n not in seen_idx:
                    prov.append(f"Add#(_i{len(seen_idx)}, "
                                f"TLog#(TAdd#({n}, 1)), {aw})")
                    seen_idx.add(n)
    L += ["    provisos (" + ", ".join(prov) + ");", ""]

    for reg in rs:
        if reg["alias"]:
            continue
        for f in reg["fields"]:
            s = _sig(reg, f) + "_r"
            init = "0" if f["reset"] is None else str(f["reset"])
            # 先看是不是数组，再看有没有存储——两者可以同时成立
            # （mbox 的硬件自旋锁就是「每把锁一份、值由硬件驱动」）。
            # 白名单管得住不认识的键，管不住不支持的组合，这一处是组合漏了。
            if reg["arr"]:
                n = reg["arr"]["count"]
                if f["vol"]:
                    L.append(f"  Vector#({n}, Wire#(Bit#({f['w']}))) {s} <- "
                             f"replicateM(mkDWire(0));")
                elif dual(f):
                    # 数组一样要定序。少了这一步，规则与总线方法同写一个元素，
                    # bsc 判定规则永不触发——mbox 的门铃就是这么不响的。
                    L.append(f"  Vector#({n}, Array#(Reg#(Bit#({f['w']})))) {s} <- "
                             f"replicateM(mkCReg(2, {init}));")
                else:
                    L.append(f"  Vector#({n}, Reg#(Bit#({f['w']}))) {s} <- "
                             f"replicateM(mkReg({init}));")
                continue
            if f["vol"]:
                # 没有存储：硬件每拍驱动，总线只是读它
                L.append(f"  Wire#(Bit#({f['w']})) {s} <- mkDWire(0);")
                continue
            if dual(f):
                # 两处写，须 CReg 定序：端口0给规则、端口1给总线方法
                L.append(f"  Reg#(Bit#({f['w']})) {s}[2] <- mkCReg(2, {init});")
            else:
                L.append(f"  Reg#(Bit#({f['w']})) {s} <- mkReg({init});")
    for reg in rs:
        if reg["alias"]:
            continue
        if reg["atomic"] == "latch-on-low":
            # 读低半时把高半锁进影子，读高半返回影子——否则两次读之间计数器会走，读出撕裂值
            L.append(f"  Reg#(Bit#({dw_i})) {reg['name']}_shadow <- mkReg(0);")
    for reg in rs:
        if reg["alias"]:
            continue
        for f in reg["fields"]:
            s = _sig(reg, f)
            if f["swacc"]:
                L.append(f"  PulseWire {s}_acc <- mkPulseWire;")
                if reg["arr"]:
                    L.append(f"  Wire#(Bit#(TLog#(TAdd#({reg['arr']['count']}, 1))))"
                             f" {s}_acc_i <- mkDWire(0);")
            if f["swmod"]:
                L.append(f"  PulseWire {s}_mod <- mkPulseWire;")
                if reg["arr"]:
                    L.append(f"  Wire#(Bit#(TLog#(TAdd#({reg['arr']['count']}, 1))))"
                             f" {s}_mod_i <- mkDWire(0);")
            if f["hwset"]:
                # 置位与总线写回撞同一拍时，靠它把置位 OR 回去
                L.append(f"  Wire#(Bit#({f['w']})) {s}_setw <- mkDWire(0);")
            # 一拍最多一次写，所以数组也只要一根线
            if f["wrdata"]:
                L.append(f"  Wire#(Bit#({f['w']})) {s}_mod_v <- mkDWire(0);")
    L.append("")

    def _fld_read(reg, f, ix=""):
        # 只写字段读回零。存是要存的（硬件那一侧要用），但声明说了软件读不到，
        # 那就不能把写进去的值漏回去——不然 sw: w 这个声明等于没写。
        if f["sw"] == "w":
            return "0"
        e = f"(zeroExtend({port(reg, f, 1, ix)}) << {f['lo']})"
        # 字段级 feature：关掉时该位读回 0，寄存器随之被优化掉
        if f["feat"] and f["feat"] != reg["feat"]:
            return f"({feat_gate(f['feat'], params)} ? {e} : 0)"
        return e

    def read_expr(reg, ix=""):
        if not reg["shaped"]:
            f = reg["fields"][0]
            if f["sw"] == "w":
                return "0"
            return f"zeroExtend({port(reg, f, 1, ix)})"
        parts = [_fld_read(reg, f, ix) for f in reg["fields"]]
        return " |\n                      ".join(parts)

    # 非法写保持原值（xrspec/regmap.md 八之四）：判定只看写进来的值与特性开关
    for reg in rs:
        if reg["alias"]:
            continue
        for f in reg["fields"]:
            if f["legal"] is not None:
                L += [f"  function Bool legal_{_sig(reg, f)}(Bit#({f['w']}) v);",
                      f"    return {_legal_bsv(f, params)};",
                      "  endfunction", ""]

    L += ["  RegIf#(aw, dw) rf = interface RegIf;",
          "    method ActionValue#(RegRsp#(dw)) access(RegReq#(aw, dw) r);",
          "      Bit#(dw) rd = 0;", "      Bool err = True;   // 先假定未命中",
          f"      Bit#({aw}) off = truncate(r.addr);",
          # 数组顶到地址空间天花板时 base + span 会在 aw 位里回绕成 0，
          # 上界判据恒假、整块数组从总线上消失。范围检查一律在更宽的类型里算。
          f"      Bit#({aw + 8}) offw = zeroExtend(off);",
          "      Bit#(dw) wd = r.wdata;"]
    # 数组与宽寄存器：份数可能是参数，Python 展不开，只能生成动态索引
    for reg in [x for x in rs if x["arr"] or x["rw"] > dw_i]:
        f = reg["fields"][0]
        base = reg["offset"]
        words = reg["rw"] // dw_i
        stride = reg["arr"]["stride"] if reg["arr"] else reg["rw"] // 8
        cnt = reg["arr"]["count"] if reg["arr"] else 1
        span = f"fromInteger(valueOf({cnt}))*{stride}" if isinstance(cnt, str) else f"{cnt*stride}"
        idx = f"((offw - {aw + 8}'h{base:0{hexw}X}) / {stride})"
        # 脉冲下标仍从窄偏移算。进到这个分支时 off >= base 已经成立，
        # 减法不会借位；用宽的那个会把加宽泄漏进手写 IP 的 proviso 里。
        nidx = f"((off - {aw}'h{base:0{hexw}X}) / {stride})"
        sub = (f"((offw - {aw + 8}'h{base:0{hexw}X}) % {stride})"
               if words > 1 or reg["arr"] else "0")
        # 总线走 CReg 的端口 1，规则走端口 0——软硬双写的字段靠这个定序
        ix = f"[{idx}]" if reg["arr"] else ""
        tgt = port(reg, f, 1, ix)
        # 步长比元素宽的数组，元素只占步长的头一段——只查外层范围的话，
        # 它会把整个步长都吃掉。PLIC 的 thresh（步长 4096）与 claim（base+4，
        # 同样步长 4096）就是这么撞在一起的：写 claim 实际写进了 thresh。
        elemBytes = (reg["rw"] // 8) if reg["arr"] else stride
        inElem = (f" && {sub} < {elemBytes}"
                  if reg["arr"] and stride > elemBytes else "")
        # 特性关掉的数组要跟标量一样整个消失。这条路径原来根本没查 feature，
        # 于是 rtc 的 alarm、aclint 的 ssip 在特性关掉时照样能读能写——
        # 而一致性测试只走标量寄存器，正好看不见。
        gate = f" && {feat_gate(reg['feat'], params)}" if reg["feat"] else ""
        wide = aw + 8
        L += [f"      if (offw >= {wide}'h{base:0{hexw}X} && "
              f"offw < {wide}'h{base:0{hexw}X} + {span}{inElem}{gate}) begin",
              "        err = False;"]
        if words > 1 and reg["shaped"]:
            raise Bad(f"{reg['name']}：比总线宽的寄存器本版只支持从第 0 位起的单字段")
        if words == 1 and reg["shaped"]:
            # 数组也可以是多字段的（pinmux 的 pad 有五个）。原来这条路径只译
            # fields[0]，另外四个字段有寄存器、有方法，总线上却根本访问不到。
            L += [f"        Bit#(dw) cur = {read_expr(reg, ix)};",
                  "        Bit#(dw) nw = applyStrb(cur, wd, r.wstrb);"]
            # 写一清零只清写进来的 1：没选通的字节不算写了 1
            if any(g.get("onwrite") in ("woclr", "woset", "wot") for g in reg["fields"]):
                L.append("        Bit#(dw) wz = applyStrb(0, wd, r.wstrb);")
            if any(g.get("onwrite") in ("wzs", "wzc") for g in reg["fields"]):
                L.append("        Bit#(dw) w0 = applyStrb(0, ~wd, r.wstrb);")
            L.append("        if (r.write) begin")
            for g in reg["fields"]:
                if g["sw"] in ("rw", "w") and not g["vol"]:
                    asn = (f"{port(reg, g, 1, ix)} <= "
                           f"nw[{g['hi']}:{g['lo']}]{setback(reg, g)};")
                    # 多字段与数组这几条原来没管 woclr，写 1 去清反而置上（onew 的 status.done）
                    ow = g.get("onwrite")
                    if ow in ("woclr", "woset", "wot", "wzs", "wzc"):
                        t = port(reg, g, 1, ix)
                        sl = f"[{g['hi']}:{g['lo']}]"
                        op_expr = {"woclr": f"({t} & ~wz{sl})", "woset": f"({t} | wz{sl})", "wot": f"({t} ^ wz{sl})", "wzs": f"({t} | w0{sl})", "wzc": f"({t} & ~w0{sl})"}[ow]
                        asn = f"{t} <= {op_expr}{setback(reg, g)};"
                    if g["legal"] is not None:
                        asn = f"if (legal_{_sig(reg, g)}(nw[{g['hi']}:{g['lo']}])) {asn}"
                    if g["feat"] and g["feat"] != reg["feat"]:
                        L.append(f"          if ({feat_gate(g['feat'], params)}) {asn}")
                    else:
                        L.append(f"          {asn}")
                if g["swmod"]:
                    L.append(f"          {_sig(reg, g)}_mod.send();")
                    L.append(f"          {_sig(reg, g)}_mod_i <= truncate({nidx});")
                if g["wrdata"]:
                    L.append(f"          {_sig(reg, g)}_mod_v"
                             f" <= nw[{g['hi']}:{g['lo']}];")
            L += ["        end else begin", "          rd = cur;"]
            for g in reg["fields"]:
                if g["swacc"]:
                    L.append(f"          {_sig(reg, g)}_acc.send();")
                    L.append(f"          {_sig(reg, g)}_acc_i <= truncate({nidx});")
            L += ["        end"]
        elif words == 1:
            if f["vol"]:
                L += [f"        rd = zeroExtend({tgt});   // 硬件驱动，总线只读"]
            elif f["onread"]:
                v = "'1" if f["onread"] == "rset" else "0"
                L += [f"        rd = zeroExtend({tgt});",
                      f"        if (r.write) {tgt} <= truncate(wd);",
                      f"        else {tgt} <= {v};"]
            else:
                put = f"{tgt} <= truncate(wd);"
                ow = f.get("onwrite")
                if ow == "woclr":
                    put = f"{tgt} <= {tgt} & ~truncate(wd);"
                elif ow == "woset":
                    put = f"{tgt} <= {tgt} | truncate(wd);"
                elif ow == "wot":
                    put = f"{tgt} <= {tgt} ^ truncate(wd);"
                if f["legal"] is not None:
                    put = f"begin if (legal_{_sig(reg, f)}(truncate(wd))) {put} end"
                L.append(f"        if (r.write) {put}")
                if f["sw"] != "w":
                    L.append(f"        else rd = zeroExtend({tgt});")
            ix = f" {_sig(reg, f)}_acc_i <= truncate({nidx});" if reg["arr"] else ""
            if f["swacc"]:
                L += [f"        if (!r.write) begin"
                      f" {_sig(reg, f)}_acc.send();{ix} end"]
            ix = f" {_sig(reg, f)}_mod_i <= truncate({nidx});" if reg["arr"] else ""
            if f["swmod"]:
                v = (f" {_sig(reg, f)}_mod_v <= truncate(wd);"
                     if f["wrdata"] else "")
                L += [f"        if (r.write) begin"
                      f" {_sig(reg, f)}_mod.send();{ix}{v} end"]
        else:
            hi = f"{tgt}[{reg['rw']-1}:{dw_i}]"
            lo = f"{tgt}[{dw_i-1}:0]"
            # 寄存器是字面宽度，总线是类型参数，边界上必须过渡
            wdn = f"Bit#({dw_i})' (truncate(wd))"
            # 比总线宽的寄存器要「读改写」：只写得了一半，另一半得读回来拼上。
            # **但软件写不了的字段不能生成写路径**——原来无论 sw 是什么都生成，
            # 于是 `sw: r` 的寄存器软件照样改得动；而 volatile 字段落在 DWire 上，
            # 「读回另一半再写回去」当场就是组合环（G0032），plic 把 pending
            # 加宽到两个字时撞出来的正是这一条。
            wr_ok = f["sw"] in ("rw", "w")
            L.append(f"        Bool isHi = ({sub} >= {dw_i//8});")
            if wr_ok:
                L += ["        if (r.write) begin",
                      f"          if (isHi) {tgt} <= {{{wdn}, {lo}}};",
                      f"          else      {tgt} <= {{{hi}, {wdn}}};",
                      "        end else begin"]
            else:
                L.append("        if (!r.write) begin")
            if reg["atomic"] == "latch-on-low":
                L += [f"          if (isHi) rd = zeroExtend({reg['name']}_shadow);",
                      f"          else begin rd = zeroExtend({lo});"
                      f" {reg['name']}_shadow <= {hi}; end"]
            else:
                L += [f"          rd = isHi ? zeroExtend({hi}) : zeroExtend({lo});"]
            L += ["        end"]
            # 比总线宽的寄存器此前根本不发 swacc/swmod：清单里写了、接口上有、
            # 恒为 False——「声明了没人实现」的另一种形态，而且这一种连门禁都
            # 看不出来，因为方法确实存在。写哪一半都算「软件写过这个寄存器」：
            # 「写了就重新武装」这类用法不在乎是哪一半。
            ixa = f" {_sig(reg, f)}_acc_i <= truncate({nidx});" if reg["arr"] else ""
            if f["swacc"]:
                L += [f"        if (!r.write) begin"
                      f" {_sig(reg, f)}_acc.send();{ixa} end"]
            ixm = f" {_sig(reg, f)}_mod_i <= truncate({nidx});" if reg["arr"] else ""
            if f["swmod"]:
                v = (f" {_sig(reg, f)}_mod_v <= truncate(wd);"
                     if f["wrdata"] else "")
                L += [f"        if (r.write) begin"
                      f" {_sig(reg, f)}_mod.send();{ixm}{v} end"]
        L += ["      end"]
    L += ["      case (off)"]
    by_name = {x["name"]: x for x in rs}
    for reg in rs:
        if reg["arr"] or reg["rw"] > dw_i:
            continue
        # 别名的读写落在目标的信号上，只露它列出来的那几个字段——
        # 于是 sstatus 天然就是 mstatus 的掩码视图，不是第二份状态。
        src = reg
        if reg["alias"]:
            tgt = by_name[reg["alias"]]
            keep = {f["name"] for f in reg["fields"]}
            src = {**tgt,
                   "fields": [f for f in tgt["fields"] if f["name"] in keep]}
        body = []
        if src["shaped"]:
            # 先拼当前值、套完字节选通再切回各字段——逐字段套选通会算错，
            # 因为选通按字节给，字段边界不一定对齐字节。
            body.append(f"Bit#(dw) cur = {read_expr(src)};")
            body.append("Bit#(dw) nw = applyStrb(cur, wd, r.wstrb);")
            if any(f.get("onwrite") in ("woclr", "woset", "wot") for f in src["fields"]):
                body.append("Bit#(dw) wz = applyStrb(0, wd, r.wstrb);")
            if any(f.get("onwrite") in ("wzs", "wzc") for f in src["fields"]):
                body.append("Bit#(dw) w0 = applyStrb(0, ~wd, r.wstrb);")
            body.append("if (r.write) begin")
            for f in src["fields"]:
                if f["sw"] in ("rw", "w") and not f["vol"]:
                    tgtp = port(src, f, 1)
                    asn = (f"{tgtp} <= nw[{f['hi']}:{f['lo']}]"
                           f"{setback(src, f)};")
                    ow = f.get("onwrite")
                    if ow in ("woclr", "woset", "wot", "wzs", "wzc"):
                        sl = f"[{f['hi']}:{f['lo']}]"
                        op_expr = {"woclr": f"({tgtp} & ~wz{sl})", "woset": f"({tgtp} | wz{sl})", "wot": f"({tgtp} ^ wz{sl})", "wzs": f"({tgtp} | w0{sl})", "wzc": f"({tgtp} & ~w0{sl})"}[ow]
                        asn = f"{tgtp} <= {op_expr}{setback(src, f)};"
                    if f["legal"] is not None:
                        asn = f"if (legal_{_sig(src, f)}(nw[{f['hi']}:{f['lo']}])) {asn}"
                    if f["feat"] and f["feat"] != reg["feat"]:
                        body.append(f"  if ({feat_gate(f['feat'], params)}) {asn}")
                    else:
                        body.append(f"  {asn}")
                if f["swmod"]:
                    body.append(f"  {_sig(src, f)}_mod.send();")
                # 标量这两条原来只发脉冲不交值，_wr_val 恒为零；数组那两条一直是对的
                if f["wrdata"]:
                    body.append(f"  {_sig(src, f)}_mod_v <= nw[{f['hi']}:{f['lo']}];")
            body.append("end else begin")
            body.append("  rd = cur;")
            for f in src["fields"]:
                if f["swacc"]:
                    body.append(f"  {_sig(src, f)}_acc.send();")
            body.append("end")
        else:
            f = src["fields"][0]
            wr = port(src, f, 1)
            sb = setback(src, f)
            ow = f.get("onwrite")
            if ow in ("woclr", "woset", "wot"):
                op = {"woclr": f"{wr} & ~truncate(wd)", "woset": f"{wr} | truncate(wd)", "wot": f"{wr} ^ truncate(wd)"}[ow]
                body = [f"if (r.write) {wr} <= ({op}){sb};", f"else rd = zeroExtend({wr});"]
            elif f["legal"] is not None:
                nv = f"Bit#({f['w']}) nv = truncate(applyStrb(zeroExtend({wr}), wd, r.wstrb));"
                body = [f"if (r.write) begin {nv} if (legal_{_sig(src, f)}(nv)) {wr} <= nv; end"]
                if f["sw"] == "rw":
                    body.append(f"else rd = zeroExtend({wr});")
            elif f["vol"] and f["sw"] in ("rw", "w"):
                # volatile 字段没有存储，那根线归硬件的 _in 驱动；软件的写只发脉冲、交写进来的值，
                # 不能再往线上写——与 _in 抢同一个 wset，总线访问会被每拍驱动的规则饿死（sdhci 的 PIO 口）
                body = [f"if (!r.write) rd = zeroExtend({wr});"] if f["sw"] == "rw" else []
            elif f["sw"] == "rw":
                body = [f"if (r.write) {wr} <= truncate("
                        f"applyStrb(zeroExtend({wr}), wd, r.wstrb)){sb};",
                        f"else rd = zeroExtend({wr});"]
            elif f["sw"] == "r":
                body = [f"rd = zeroExtend({wr});"]
            elif f["onread"]:
                # 读回旧值，同一拍把字段置位（取锁）或清零（读后清）
                v = "'1" if f["onread"] == "rset" else "0"
                body = [f"rd = zeroExtend({wr});",
                        f"if (r.write) {wr} <= truncate(applyStrb(zeroExtend({wr}), wd, r.wstrb));",
                        f"else {wr} <= {v};"]
            else:
                body = [f"if (r.write) {wr} <= truncate(applyStrb(zeroExtend({wr}), wd, r.wstrb));"]
            # 单字段寄存器也要发脉冲。之前只有多字段那一支发了，于是
            # wdt 的喂狗、i2c 的收发、emac 的收发长度全都收不到通知——
            # 硬件那一侧永远等不到「软件写过了」。
            if f["swmod"] and f["wrdata"]:
                body.append(f"if (r.write) begin {_sig(src, f)}_mod.send();"
                            f" {_sig(src, f)}_mod_v <= truncate(wd); end")
            elif f["swmod"]:
                body.append(f"if (r.write) {_sig(src, f)}_mod.send();")
            if f["swacc"]:
                body.append(f"if (!r.write) {_sig(src, f)}_acc.send();")
        arm = "\n               ".join(body)
        if reg["feat"]:
            L += [f"        {aw}'h{reg['offset']:0{hexw}X}: if ({feat_gate(reg['feat'], params)}) begin",
                  "                 err = False;",
                  f"                 {arm}", "               end else err = True;"]
        else:
            L.append(f"        {aw}'h{reg['offset']:0{hexw}X}: begin err = False; {arm} end")
    L += ["        default: noAction;", "      endcase",
          "      return RegRsp { rdata: rd, err: err };",
          "    endmethod", "  endinterface;", "", "  interface regs = rf;"]

    for reg in rs:
        if reg["alias"]:
            continue
        for f in reg["fields"]:
            s = _sig(reg, f)
            if reg["arr"]:
                n = reg["arr"]["count"]
                el = f"{s}_r[i][0]" if dual(f) else f"{s}_r[i]"
                if f["vol"] and f["hw"] in ("w", "rw"):
                    L += [f"  method Action {s}_in(Vector#({n}, Bit#({f['w']})) v);",
                          f"    for (Integer i = 0; i < valueOf({n}); i = i + 1)",
                          f"      {s}_r[i] <= v[i];",
                          "  endmethod"]
                if f["swacc"]:
                    L += [f"  method Bool {s}_rd = {s}_acc;",
                          f"  method {s}_rd_i = {s}_acc_i;"]
                if f["swmod"]:
                    L += [f"  method Bool {s}_wr = {s}_mod;",
                          f"  method {s}_wr_i = {s}_mod_i;"]
                if f["wrdata"]:
                    L.append(f"  method Bit#({f['w']}) {s}_wr_val = {s}_mod_v;")
                if f["hw"] in ("r", "rw") and not f["vol"]:
                    if dual(f):
                        L += [f"  method Vector#({n}, Bit#({f['w']})) {s};",
                              f"    Vector#({n}, Bit#({f['w']})) o = newVector;",
                              f"    for (Integer i = 0; i < valueOf({n}); i = i + 1)",
                              f"      o[i] = {s}_r[i][0];",
                              "    return o;", "  endmethod"]
                    else:
                        L.append(f"  method {s} = readVReg({s}_r);")
                if f["hw"] in ("w", "rw") and not f["vol"]:
                    if f["hweach"]:
                        L += [f"  method Action {s}_in("
                              f"Vector#({n}, Maybe#(Bit#({f['w']}))) v);",
                              f"    for (Integer i = 0; i < valueOf({n}); i = i + 1)",
                              "      if (v[i] matches tagged Valid .x)",
                              f"        {el} <= x;",
                              "  endmethod"]
                    else:
                        L += [f"  method Action {s}_in("
                              f"Bit#(TLog#(TAdd#({n}, 1))) i, Bit#({f['w']}) v);",
                              f"    {el} <= v;",
                              "  endmethod"]
                continue
            if f["hw"] in ("r", "rw") and not f["vol"]:
                L.append(f"  method Bit#({f['w']}) {s} = {port(reg, f, 0)};")
            if f["hw"] in ("w", "rw"):
                L.append(f"  method Action {s}_in(Bit#({f['w']}) v);"
                         f" {port(reg, f, 0)} <= v; endmethod")
            if f["hwset"]:
                L.append(f"  method Action {s}_set(Bit#({f['w']}) v);"
                         f" {port(reg, f, 0)} <= {port(reg, f, 0)} | v;"
                         f" {s}_setw <= v; endmethod")
            if f["swacc"]:
                L.append(f"  method Bool {s}_rd = {s}_acc;")
            if f["swmod"]:
                L.append(f"  method Bool {s}_wr = {s}_mod;")
            if f["wrdata"]:
                L.append(f"  method Bit#({f['w']}) {s}_wr_val = {s}_mod_v;")
    L += ["endmodule", "", "endpackage"]
    return "\n".join(L) + "\n"


def header(pkg: Pkg) -> str:
    spec = pkg.regmap
    ip = spec.get("ip", pkg.name)
    U = ip.upper()
    L = ["/* 由 regmap.yaml 生成，勿手改。 */", f"#ifndef {U}_H", f"#define {U}_H", "",
         f"#define {U}_BASE {spec['base']}"]
    raw_regs = list(spec.get("regs", []) or [])
    for rf in spec.get("regfiles", []) or []:
        rf_base = int(str(rf.get("offset", 0)), 0)
        rf_cnt = int(rf.get("count", 1))
        rf_stride = int(str(rf.get("stride", 0)), 0)
        for idx in range(rf_cnt):
            sfx = f"_{idx}" if rf_cnt > 1 else ""
            for sub in rf.get("regs", []) or []:
                raw_regs.append({**sub, "name": f"{rf['name']}{sfx}_{sub['name']}",
                                 "offset": rf_base + idx * rf_stride + int(str(sub["offset"]), 0)})
    enums_map = spec.get("enums") or {}
    for r in raw_regs:
        off = int(str(r["offset"]), 0)
        c = f"  /* {r['desc']} */" if r.get("desc") else ""
        L.append(f"#define {U}_{r['name'].upper()} {off:#06x}{c}")
        for f in r.get("fields") or []:
            enc = f.get("encode")
            if isinstance(enc, str):
                enc = enums_map.get(enc)
            if isinstance(enc, dict):
                for ek, ev in enc.items():
                    L.append(f"#define {U}_{r['name'].upper()}_{f['name'].upper()}_{str(ek).upper()} {int(ev)}")
    L += ["", "#endif", ""]
    return "\n".join(L)


def generate(pkg: Pkg, bsv_dir: pathlib.Path, sw_dir: pathlib.Path):
    if not pkg.regmap:
        return
    bsv_dir.mkdir(parents=True, exist_ok=True)
    sw_dir.mkdir(parents=True, exist_ok=True)
    ip = pkg.regmap.get("ip", pkg.name)
    (bsv_dir / f"{_cap(ip)}Regs.bsv").write_text(bsv(pkg), encoding="utf-8")
    (sw_dir / f"{ip}.h").write_text(header(pkg), encoding="utf-8")
