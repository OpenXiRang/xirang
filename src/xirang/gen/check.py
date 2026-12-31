"""IP 的实现有没有兑现清单——认识 BSV 的只有这个包，所以这两条门禁住在这里。
"""
from collections.abc import Mapping
import pathlib
import re

from xirang.core import ext
from xirang.core.manifest import Bad, Pkg

BUS_PKGS = frozenset({"amba", "tilelink", "wishbone", "obi", "avalon", "ucie"})
PDK_CELL_RE = re.compile(
    r"\b(?:ics55_|sky130_|sg13g2_|gf180mcu_|S55N|SP22|tc_io_)\w+"
)


def check_dip_purity(pkg: Pkg) -> list[str]:
    """XR-DIP-001: 非装配 ip 不得在生产 deps 中直接依赖总线协议仓（应移至 dev_deps）。"""
    if pkg.is_library or pkg.is_target or pkg.is_assembly:
        return []
    bad = sorted(d for d in (pkg.ip.get("deps") or {}) if d in BUS_PKGS)
    if not bad:
        return []
    return [f"XR-DIP-001 {pkg.name}: 生产 deps 直接依赖总线协议仓 {bad}，请移入 dev_deps"]


def check_tech_purity(pkg: Pkg) -> list[str]:
    """XR-TECH-001: 非 target 包源码严禁直连具体 PDK 工艺原语或焊盘单元。"""
    if pkg.is_target:
        return []
    hits: list[str] = []
    for src in pkg.dirs("hwsrc"):
        if not src.is_dir():
            continue
        for f in sorted(src.rglob("*")):
            if not f.is_file() or f.suffix not in (".bsv", ".bs", ".v", ".sv", ".vhd"):
                continue
            txt = f.read_text(encoding="utf-8", errors="ignore")
            for m in PDK_CELL_RE.finditer(txt):
                hits.append(f"{f.name}:{m.group(0)}")
                if len(hits) >= 5:
                    break
    if not hits:
        return []
    return [f"XR-TECH-001 {pkg.name}: 非 target 包直连具体工艺单元 {hits}"]


def check_rdl_reset_readback(pkg: Pkg, gen_file: pathlib.Path) -> list[str]:
    """XR-GEN-001 (B10 ConfigClosureABI): 回读校验 regmap.yaml reset 与生成 RTL 一致。"""
    rm = pkg.regmap
    if not rm or not gen_file.is_file():
        return []
    txt = gen_file.read_text(encoding="utf-8", errors="ignore")
    out: list[str] = []
    pat_tmpl = r"\b{sig}(?:\[2\])?\s*<-\s*(?:replicateM\(\s*)?(?:mkCReg\(\s*2\s*,|mkReg\(|mkConfigReg\()\s*([^);\n]+)"
    for reg in rm.get("regs") or []:
        if reg.get("alias"):
            continue
        fields = reg.get("fields") or []
        multi = len(fields) > 1
        for f in fields:
            if f.get("volatile") or f.get("reset") is None:
                continue
            sig = (reg["name"] if not multi and f["name"] == "val" else f"{reg['name']}_{f['name']}") + "_r"
            m = re.search(pat_tmpl.format(sig=re.escape(sig)), txt)
            if not m:
                out.append(f"XR-GEN-001 {pkg.name}: RTL 中找不到 {sig} 的复位声明（期望 {f['reset']}）")
                continue
            got_raw = m.group(1).strip()
            try:
                got_val = int(got_raw, 0)
                want_val = int(f["reset"])
                if got_val != want_val:
                    out.append(f"XR-GEN-001 {pkg.name}: {sig} RDL↔RTL 复位值漂移（RDL={want_val}, RTL={got_val}）")
            except ValueError:
                if got_raw != str(f["reset"]).strip():
                    out.append(f"XR-GEN-001 {pkg.name}: {sig} RDL↔RTL 复位表达不一致（{got_raw} vs {f['reset']}）")
    return out


def dead_inputs(pkg: Pkg) -> list[str]:
    """引脚驱进来的值，模块里得真的读。

    `i2c` 的 `scl_in` 就这么躺着：接口上有、`always_enabled` 每拍都驱、
    模块里一次也没读——于是时钟延展完全不认，而调度门禁与寄存器一致性
    都查不出来。同一类的还有 `aclint` 那根没人接的 SSWI 出线。

    判据很直接：`mkBypassWire` / `mkDWire` 声明出来的线，除了声明那一行
    与写它的那一行之外，还得在别处出现过。

    与 test.unused、test.noarea 一样双向成立：写进 test.deadread 的名字
    如果其实已经被读了，同样报错——豁免名单不许留着过期的条目。
    """
    srcs = [d for d in pkg.dirs("hwsrc") if d.is_dir()]
    if not srcs:
        return []
    out: list[str] = []
    dead: list[str] = []
    files = sorted(f for d in srcs
                   for f in list(d.rglob("*.bsv")) + list(d.rglob("*.bs")))
    for f in files:
        src = f.read_text(encoding="utf-8", errors="ignore")
        # 原来只认 BSV 的写法，.bs 里的线一根都看不见。BH 的线是 `x :: Wire t <- mkBypassWire`，
        # 或者先签名、下一行再 `x <- mkDWire 0`；注释是 `--`，写是 `:=`，而 `<=` 在 BH 里是比较、算读
        bh = f.suffix == ".bs"
        decl = (r"^\s*(\w+)\s*(?:::[^\n]*?)?<-\s*mk(?:Bypass|D)Wire\b" if bh
                else r"^\s*Wire#\([^;]*?\)\s+(\w+)\s*<-\s*mk(?:Bypass|D)Wire")
        for m in re.finditer(decl, src, re.M):
            name = m.group(1)
            uses = 0
            for line in src.splitlines():
                bare = line.split("--" if bh else "//")[0]
                if re.search(rf"\b{name}\b", bare) is None:
                    continue
                if re.search(rf"\b{name}\s*(?:::[^\n]*)?<-\s*mk", bare):
                    continue          # 声明
                if bh and re.search(rf"^\s*{name}\s*::", bare):
                    continue          # BH 的类型签名
                if re.search(rf"\b{name}\s*(?:\._write\b|:=)" if bh
                             else rf"\b{name}\s*(?:\._write\(|<=)", bare):
                    continue          # 只是在写它
                uses += 1
            if uses == 0:
                dead.append(name)
    declared = list((pkg.ip.get("test") or {}).get("deadread") or [])
    for name in dead:
        if name not in declared:
            out.append(f"{name} 只写不读——引脚驱进来了，逻辑里一次也没用过。"
                       f"确实不需要就写进 ip.yaml 的 test.deadread 并说明理由")
    stale = [x for x in declared if x not in dead]
    if stale:
        out.append(f"test.deadread 里这几个其实已经被读了，删掉 {sorted(stale)}")
    return out


def unused_methods(pkg: Pkg, gen_file: pathlib.Path) -> list[str]:
    """寄存器接口暴露的方法，实现里得真的用到。

    只在清单里、实现里没人读的字段是最贵的错：不报错、不告警，面板还会
    认真地把它标价为零。`emac` 的 `ctrl.loop` 就这么躺着——寄存器写得进去，
    环回一次也没发生过。

    确实用不到的，写进 ip.yaml 的 test.unused 并说明理由。那份名单反过来
    也要成立：名单里的方法一旦被用上了，或者压根不存在，同样报错。
    """
    src = "".join(
        f.read_text(encoding="utf-8", errors="ignore")
        for f in sorted(g for d in pkg.dirs("hwsrc")
                        for g in list(d.rglob("*.bsv")) + list(d.rglob("*.bs"))))
    # 只看本包这一份。输出目录是跨包复用的，通配一扫就把上一个包留下的
    # 寄存器组也算进来，报出一长串别人的方法。
    if not gen_file.is_file():
        raise Bad(f"{pkg.name} 有寄存器图，却没生成出 {gen_file.name}")
    out: list[str] = []
    names: list[str] = []
    ifc = gen_file.read_text(encoding="utf-8").split("endinterface")[0]
    # 返回类型里有空格的方法（Bit#(TLog#(TAdd#(contexts, 1))) 这种）不能用
    # 「method 类型 名字」去套——原来的正则把它们整个漏掉，plic 的两个下标
    # 方法于是从来没被查过。改成：method 之后第一个「标识符紧跟 ; 或 (」。
    for line in ifc.splitlines():
        m = re.search(r"\bmethod\b(.*)", line.split("//")[0])
        if not m:
            continue
        g = re.search(r"(\w+)\s*[;(]", m.group(1))
        if g and g.group(1) != "regs" and g.group(1) not in names:
            names.append(g.group(1))
    declared = list((pkg.ip.get("test") or {}).get("unused") or [])
    bogus = [n for n in declared if n not in names]
    if bogus:
        out.append(f"test.unused 提到寄存器接口里没有的方法 {sorted(bogus)}")
    dead = [n for n in names if f".{n}" not in src]
    stale = [n for n in declared if n in names and n not in dead]
    if stale:
        out.append(f"test.unused 里这几个其实已经用上了，删掉 {sorted(stale)}")
    left = [n for n in dead if n not in declared]
    if left:
        out.append(f"寄存器图声明了、实现里没人用：{sorted(left)}"
                   f"——要么实现，要么写进 ip.yaml 的 test.unused 并说明为什么")
    return out

def no_overlap(pkg: Pkg) -> list[str]:
    """任何**合法配置**下都不许有两个寄存器占同一个地址。

    数组的长度是旋钮，所以重叠只在某些取值下才出现，而生成的 BSV 是参数化的
    （长度那一头写成 `valueOf(channels)`），生成时根本看不见具体地址。所以这条
    按参数的**取值范围上限**算——证的是「没有一种合法配置会重叠」，比逐点检查强。

    `timer` 就栽在这里：捕获数组从 0x30 起、步长 4，四路以内相安无事，**八路
    压到 0x40 的 ista 上**，而默认矩阵里恰好有 channels=8 那一点，跑了几十次
    都没人出声——软件读 capt[4] 读到的是中断状态，写 ista 清中断顺手改掉 capt[5]。
    """
    rm = pkg.regmap
    if not rm:
        return []
    dw = int(((rm.get("contract") or {}).get("dw")) or 32)
    word = max(dw // 8, 4)
    params = pkg.ip.get("params") or {}

    def most(count) -> int:
        """这个长度最大能到多少。"""
        if str(count).isdigit():
            return int(count)
        spec = params.get(str(count)) or {}
        if rng := spec.get("range"):
            return int(rng[1])
        if (d := spec.get("default")) is not None:
            return int(d)
        return 1

    taken: dict[int, str] = {}
    out: list[str] = []
    for r in rm.get("regs") or []:
        arr = r.get("array") or {}
        n = most(arr["count"]) if arr else 1
        stride = int(arr.get("stride") or word)
        width = int(r.get("width") or dw)
        words = max(1, -(-width // dw))
        for k in range(n):
            for w in range(words):
                at = int(r["offset"]) + k * stride + w * word
                who = taken.get(at)
                if who and who != r["name"]:
                    out.append(
                        f"{who} 与 {r['name']} 在 {at:#06x} 上重叠"
                        f"——软件读到的会是另一个寄存器。"
                        f"数组按参数范围的上限算，所以这在某个合法配置下就会发生")
                    return out
                taken[at] = r["name"]
    size = rm.get("size")
    if size is not None and taken and max(taken) >= int(size):
        out.append(f"寄存器排到了 {max(taken):#06x}，超出声明的 size {int(size):#06x}")
    return out


def check_bsv_shadowing(top: Pkg, closure: Mapping[str, Pkg]) -> list[str]:
    """XR-PKG-001: 依赖闭包内不得出现同名 .bsv/.bs 模块，防止全局搜索路径遮蔽。"""
    owners: dict[str, set[str]] = {}
    seen: dict[str, Pkg] = {p.name: p for p in closure.values()}
    seen[top.name] = top
    for pname, pkg in sorted(seen.items()):
        for src in pkg.dirs("hwsrc"):
            if not src.is_dir():
                continue
            for f in sorted(src.iterdir()):
                if f.is_file() and f.suffix in (".bsv", ".bs"):
                    owners.setdefault(f.stem, set()).add(pname)
    out: list[str] = []
    for mod, pkgs in sorted(owners.items()):
        if len(pkgs) > 1:
            out.append(f"XR-PKG-001 {top.name}: 模块 {mod} 在多个依赖包 {sorted(pkgs)} 中重名，存在全局路径遮蔽")
    return out


def check_driver_maturity(pkg: Pkg) -> list[str]:
    """XR-DRV-001: 拒绝仍处于 planned 阶段且无可执行后端的语言驱动声明。"""
    raw = pkg.ip.get("lang", "bsv")
    langs = raw if isinstance(raw, list) else [raw]
    out: list[str] = []
    for lang in langs:
        spec = ext.REGISTRY.drivers.get(str(lang))
        if spec is not None and spec.maturity == "planned" and spec.build_fn is None:
            out.append(f"XR-DRV-001 {pkg.name}: 语言驱动 {lang!r} 尚处于 planned 阶段且无可执行后端，禁止作为可构建包声明")
    return out


from .param_parity import param_rtl_parity  # noqa: E402,F401
