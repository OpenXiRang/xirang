"""读 ip.yaml 与 regmap.yaml，带行号。行号是 computed 面板第二问的答案来源。"""
import pathlib
import re

import yaml

from xirang.core import diag
from xirang.core.errors import Bad, Loc


class _LineLoader(yaml.SafeLoader):
    pass


def _mapping(loader, node):
    m = loader.construct_mapping(node, deep=True)
    out = Loc(m)
    out.lines = {}
    for k, _v in node.value:
        out.lines[k.value] = k.start_mark.line + 1
    return out


_LineLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def load(path: pathlib.Path) -> Loc:
    if not path.exists():
        raise Bad(f"找不到 {path}")
    d = yaml.load(path.read_text(encoding="utf-8"), _LineLoader)
    if not isinstance(d, dict):
        raise Bad(f"{path} 顶层不是映射")
    d.setdefault("__path__", str(path))
    return d


def where(node, key: str, path: str) -> str:
    """某个键的来源位置，给面板用。"""
    ln = getattr(node, "lines", {}).get(key)
    return f"{path}:{ln}" if ln else path


CTRL_SHAPES = {"flat", "server", "none"}

LANGS = {
    "bsv", "bh", "verilog", "sv", "vhdl",
    "chisel", "spinal", "veryl", "amaranth", "clash", "circt",
}
MODES = {"universal", "waist"}
KINDS = {"ip", "library", "target"}

# 每种语言在树上长什么样。有了它，`lang` 才不只是一句自述。
SRC_EXT = {
    "bsv": (".bsv",),
    "bh": (".bs",),
    "verilog": (".v",),
    "sv": (".sv", ".svh"),
    "vhdl": (".vhd", ".vhdl"),
    "chisel": (".scala",),
    "spinal": (".scala",),
    "veryl": (".veryl",),
    "amaranth": (".py",),
    "clash": (".hs",),
    "circt": (".mlir",),
}
RTL_STRICT_EXTS = {
    ".bsv", ".bs", ".v", ".sv", ".vhd", ".vhdl",
    ".scala", ".veryl", ".hs", ".mlir",
}

# 源码与测试住在哪：键名与目录同名，缺省就是那个同名目录（`hwsrc: [hwsrc]`）。
# 不写死目录名，是因为规范对语言开放、黑盒的源码可能在别处、三个操作系统还可能各要各的文件——
# 三件事落在同一个机制上，比散着写死三处强。
DIR_KEYS = ("hwsrc", "swsrc", "htest", "stest")

# 生成产物在 build 下的目录名。与包里的源码目录不是一回事：那边由用户声明，
# 这边不归用户管——但名字要与内容相称，且只此一处，将来要改只改这里。
GEN_HW = "hwsrc"
GEN_SW = "sw"
GEN_TEST = "htest"

# 构建目标认哪几种驱动。名字说的是「怎么构建」，不是「构建出什么」。
DRIVERS = {"regs", "flat", "bsv", "assembly", "library", "foreign", "none"}

# 黑盒声明认的键。黑盒不解析源码，这份声明就是它的全部形状。
FOREIGN_KEYS = {"kind", "lang", "top", "rtl", "sim", "views", "params", "defines",
                "includes", "setup", "generate", "clock", "reset", "ports", "limits",
                "receipt", "unit"}
# IEEE 1800 把「文件怎么组成编译单元」留给工具定：iverilog 全部并成一个，slang 一个文件一个
UNITS = {"file", "single"}
VIEW_KEYS = {"rtl", "defines", "includes", "replace"}
EXPECT = {"eq", "ne", "ge", "le", "in"}
PH = re.compile(r"\{\{\s*(\w+)\s*\}\}")
PORT_KEYS = {"endpoint", "kind", "role", "profile", "prefix", "type", "map"}
EP_KINDS = {"transaction", "stream", "event", "physical"}

# `when` 认的平台名。不认识的值要报错：写 `when: win` 而被默默忽略，
# 比写错键更难查——那一条会在所有平台上都生效。
PLATS = {"linux", "macos", "windows"}

# 顶层键的白名单。写错一个键就被默默忽略，比报错糟得多——
# 「area」写成「areas」，价目表整个失效而没人知道。
TOP_KEYS = {*DIR_KEYS,
            "name", "version", "spec", "kind", "layer", "mode", "lang", "identity", "contract",
            "params", "features", "constraints", "area", "emit", "deps", "dev_deps",
            "provides", "requires", "providers", "target", "price", "cost_basis",
            "fabric", "socket", "sched", "noc",
            "bus", "instances", "connect", "pipe", "test", "diagnostics",
            "targets", "tasks", "guards", "profiles", "chip", "dt", "asic",
            "plugins", "hooks", "exports", "segments", "links", "patch",
            "fragments", "pinout", "clocks", "resets", "dft", "irq_ctrl", "dma_ctrl", "dmas", "__path__"}
ASIC_KEYS = {"core", "top", "frame", "mhz", "flow", "util", "skip", "signoff", "clock", "pads", "tie", "unused"}
# ecc 只许跳过这三步：两道等价比对与时序优化
ASIC_SKIPS = ("lec", "Timing optimization", "postRouteLec")
# ecc 的时序签核：单元库的角配寄生参数的角，默认十三组全算
ASIC_CORNERS = ("MAX", "WCL", "TYP", "MIN", "ML")
ASIC_RC = ("Cworst", "RCworst", "Cbest", "RCbest", "TYPICAL")
ASIC_FRAMES = {"mpc", "none"}
# 与 xirang.back.asic.FLOWS 同一张表；core 不能 import back，test_asic 核两边一致
ASIC_FLOWS = ("syn_sta", "rtl2gds", "harden", "rcx")
STRATA = frozenset({
    "L0a", "L0b", "L1", "L2", "L3a", "L3b", "L4", "L5", "L6",
    "X-Ops", "X-Target", "X-Verify",
})
DT_KEYS = {"node", "compatible", "props", "size"}


def slow_ctrl(emit: dict, vals) -> bool:
    """这一点走不走会停顿的那个控制口。

    清单校验、顶层生成与装配都要回答这一问，规则只写在这里，免得三处各认各的。
    `slow_when: true` 是给片外存储控制器这类每一笔都要等的 IP：没有同拍答的形态可选，
    不必为它编一个恒开的特性。
    """
    if not emit.get("ctrl_slow"):
        return False
    sw = emit.get("slow_when")
    return sw is True or bool(vals[sw].value)



# 从上游的常量文件里认出「一个可配置项」。`generate.expose: all` 用它
FIND = {
    "localparam": r"(?m)^[ 	]*localparam[ 	]+(?:[A-Za-z_][\w:]*[ 	]+)?(\w+)[ 	]*=[ 	]*([^;]+);",
    "parameter": r"(?m)^[ 	]*parameter[ 	]+(?:[A-Za-z_][\w:]*[ 	]+)?(\w+)[ 	]*=[ 	]*([^;]+);",
    # 结构体字面量的一项：`XLEN: unsigned'(64),`。带强转时取括号里那一截
    "field": r"(?m)^[ 	]*(\w+):[ 	]*(?:[A-Za-z_]\w*'\()?([^,\n]*?)\)?[ 	]*,",
}


def _syntaxes(g: dict) -> list[str]:
    """一份模板里可以有两种写法：常量在上面，结构体字面量在下面。"""
    sx = g.get("syntax", "localparam")
    return sx if isinstance(sx, list) else [sx]


def _guess(raw: str):
    """从上游写的默认值猜类型。猜不出就不暴露——宁可少给，不给错的。"""
    t = raw.strip()
    if t in ("1'b0", "1'b1"):
        return "bool", t == "1'b1"
    if t.isdigit():
        return "int", int(t)
    m = re.fullmatch(r"\d+'([dh])([0-9a-fA-F_]+)", t)
    if m:
        return "int", int(m.group(2).replace("_", ""), 16 if m.group(1) == "h" else 10)
    if re.fullmatch(r"[A-Za-z_]\w*::\w+", t):
        return "enum", t      # 有几档只有上游知道，清单不给就不暴露
    return None, None


def _isbool(spec: dict) -> bool:
    return spec.get("type") == "bool" or isinstance(spec.get("default"), bool)


class Pkg:
    """一个包的清单。有 instances 就是装配，没有就是叶子 IP。"""

    def __init__(self, root: pathlib.Path, *, check_files: bool = True):
        self.root = root
        self._check_files = check_files
        self.ip = load(root / "ip.yaml")
        self.name = self.ip.get("name") or root.name
        self.path = str(root / "ip.yaml")
        rm = root / "regmap.yaml"
        self.regmap = load(rm) if rm.exists() else None
        self._check()

    @property
    def kind(self) -> str:
        """ip 会被例化、library 贡献通用源码、target 提供物理工艺/FPGA 目标与标定。"""
        return self.ip.get("kind", "ip")

    @property
    def mode(self) -> str:
        """同心双模：universal（通用零 xrabi 绑定）或 waist（细腰全语义）。"""
        if m := self.ip.get("mode"):
            return str(m)
        if self.kind == "ip" and not self.ip.get("contract") and not self.is_assembly:
            langs = self.ip.get("lang", "bsv")
            lang_list = langs if isinstance(langs, list) else [langs]
            if not (set(lang_list) & {"bsv", "bh"}):
                return "universal"
        return "waist"

    @property
    def is_library(self) -> bool:
        return self.kind == "library"

    @property
    def is_target(self) -> bool:
        return self.kind == "target"

    @property
    def is_assembly(self) -> bool:
        return bool(self.ip.get("instances"))

    @property
    def layer(self) -> str | None:
        val = self.ip.get("layer")
        return str(val) if val is not None else None

    def dirs(self, key: str, plat: str | None = None) -> list[pathlib.Path]:
        """某一类源码/测试的位置。缺省是与键同名的目录；只返回真实存在的。

        返回顺序照清单写的顺序——搜索路径的先后是有意义的，不排序。
        """
        return [self.root / e for e, _ in self._entries(key, plat)
                if (self.root / e).exists()]

    def dir_why(self, key: str, plat: str | None = None) -> list[tuple[str, str]]:
        """每个位置是怎么来的：`约定` 还是 `ip.yaml 声明`。给 config --why 用。"""
        return self._entries(key, plat)

    def _entries(self, key: str, plat: str | None = None) -> list[tuple[str, str]]:
        import platform as _p
        assert key in DIR_KEYS, key
        cur = plat or {"Linux": "linux", "Darwin": "macos",
                       "Windows": "windows"}.get(_p.system(), "linux")
        raw = self.ip.get(key)
        if raw is None:
            return [(key, "约定")]
        out = []
        for e in raw:
            if isinstance(e, str):
                out.append((e, f"{self.path} 的 {key}"))
                continue
            when = e.get("when")
            if when is not None and when not in PLATS:
                raise Bad(f"{self.path}: {key} 里 when 写的是 {when!r}，"
                          f"只认 {sorted(PLATS)}")
            if when in (None, cur):
                out.append((e["path"], f"{self.path} 的 {key}"
                                       + (f"（{when} 专用）" if when else "")))
        return out

    def _check_dirs(self):
        for k in DIR_KEYS:
            raw = self.ip.get(k)
            if raw is None:
                continue
            if not isinstance(raw, list):
                raise Bad(f"{self.path}: {k} 应是列表")
            for e in raw:
                if isinstance(e, str):
                    continue
                if not isinstance(e, dict) or "path" not in e:
                    raise Bad(f"{self.path}: {k} 的每一条要么是路径，"
                              f"要么是带 path 的表，现在是 {e!r}")
                if extra := set(e) - {"path", "when"}:
                    raise Bad(f"{self.path}: {k} 里不认识的键 {sorted(extra)}")
            # 声明了就得真的在。写了个不存在的路径而被默默跳过，等于这条声明没写
            for d, _ in self._entries(k):
                if not (self.root / d).exists():
                    raise Bad(f"{self.path}: {k} 指向的 {d} 不在树上")

    def _check_lang(self, langs: list[str]):
        """声明哪种语言就得真的写哪种。

        `lang: bh` 配一棵全是 `.bsv` 的树，此前一路放行——**认识的键被默默忽略，
        比不认识的键更难查**：读清单的人会照着去找 `.bs`，找不到才知道被骗。
        """
        srcs = [d for d in self.dirs("hwsrc") if d.is_dir()]
        if not srcs:
            return
        want = {ext for x in langs if x in SRC_EXT for ext in SRC_EXT[x]}
        have_all = {f.suffix for d in srcs for f in d.rglob("*") if f.is_file()}
        have = have_all & (RTL_STRICT_EXTS | want)
        if not have:
            return
        if extra := (have & RTL_STRICT_EXTS) - want:
            raise Bad(f"{self.path}: lang 写的是 {langs}，树上却有 {sorted(extra)} "
                      f"的源码——要么改 lang，要么改源码")
        if len(langs) == 1 and not (have & want):
            miss = want - have
            raise Bad(f"{self.path}: lang 写的是 {langs}，树上一个 {sorted(miss)} "
                      f"的源码都没有")

    def _check(self):
        ip = self.ip
        self._check_dt(ip.get("dt"))
        unknown = set(ip) - TOP_KEYS
        if unknown:
            raise Bad(f"{self.path}: 不认识的顶层键 {sorted(unknown)}")
        if (m := ip.get("mode")) is not None and m not in MODES:
            raise Bad(f"{self.path}: mode={m} 只能是 {sorted(MODES)}")
        lang = ip.get("lang", "bsv")
        langs = lang if isinstance(lang, list) else [lang]
        bad = set(langs) - LANGS
        if bad:
            raise Bad(f"{self.path}: 不认识的 lang {sorted(bad)}")
        self._check_dirs()
        self._check_lang(langs)
        for k in ("name", "version", "spec"):
            if k not in ip:
                raise Bad(f"{self.path} 缺 {k}")
        if self.kind not in KINDS:
            raise Bad(f"{self.path}: kind={self.kind} 只能是 ip、library 或 target")
        if (lay := ip.get("layer")) is not None and lay not in STRATA:
            raise Bad(f"{self.path}: layer={lay!r} 不在合法层级表 {sorted(STRATA)} 内")
        if self.is_target:
            for k in ("contract", "instances"):
                if k in ip:
                    raise Bad(f"{self.path}: target 提供者不该有 {k}")
            if self.regmap:
                raise Bad(f"{self.path}: target 提供者不该有 regmap.yaml")
            self._check_v2_keys()
            return
        if self.is_library:
            # 库包不进地址图，也不是装配，所以这两样没有意义。
            # 旋钮反倒是库包比 IP 更多的东西——Apb4 从头到尾按 aw/dw 写，
            # 禁掉旋钮等于让总线库只能在一种位宽下被测。
            for k in ("contract", "instances"):
                if k in ip:
                    raise Bad(f"{self.path}: 库包不该有 {k}——"
                              f"它不进地址图，也不是装配")
            if self.regmap:
                raise Bad(f"{self.path}: 库包不该有 regmap.yaml")
            # 但库里的模块确实会被例化（总线绑定器每个总线端口一个），
            # 那笔面积就该记在实现它的包上。库没有旋钮，所以只能是定值。
            a = ip.get("area") or {}
            if a and set(a.get("base") or {}) - {"fixed"}:
                raise Bad(f"{self.path}: 库包的 area 只能是定值——本版还没有按库包旋钮量的价目表")
            if set(a) - {"base", "model", "error", "corner", "assembly",
                         "probe"}:
                raise Bad(f"{self.path}: 库包的 area 有不认识的键")
            return
        feats = ip.get("features", {}) or {}
        params = ip.get("params", {}) or {}
        for fn, f in feats.items():
            t = f.get("type", "bool")
            if t not in ("bool", "choice", "int"):
                raise Bad(f"{self.path}: feature {fn} 的 type={t} 不支持")
            if t == "int":
                r = f.get("range")
                if r and not (r[0] <= f.get("default", r[0]) <= r[1]):
                    raise Bad(f"{self.path}: feature {fn} 的默认值超出 range")
            for dep in f.get("depends", []) or []:
                if dep not in feats:
                    raise Bad(f"{self.path}: {fn} 依赖了不存在的 {dep}")
        for pn, p in params.items():
            if p.get("type", "int") not in ("int", "choice"):
                raise Bad(f"{self.path}: param {pn} 的 type={p['type']} 不支持")
            r = p.get("range")
            if r and not (r[0] <= p.get("default", r[0]) <= r[1]):
                raise Bad(f"{self.path}: param {pn} 的默认值超出 range")
        # 档位旋钮两处都能写：定宽的写 params（变成数值类型参数），开关的写 features
        for kn, k in {**feats, **params}.items():
            if k.get("type") != "choice":
                continue
            if not k.get("values"):
                raise Bad(f"{self.path}: choice {kn} 没有 values")
            if k.get("default") not in k["values"]:
                raise Bad(f"{self.path}: choice {kn} 的默认值不在 values 里")
        # area 的键也进白名单。顶层键早就查了（D121），里面这一层一直没查——
        # 而写错一个键的后果跟写错 area 一样：整条价目静默失效。
        a = ip.get("area") or {}
        unknown = set(a) - {"base", "params", "margin", "model", "error",
                            "measured", "corner", "assembly"}
        if unknown:
            raise Bad(f"{self.path}: area 有不认识的键 {sorted(unknown)}")
        for pn in (a.get("params") or {}):
            if pn not in params:
                raise Bad(f"{self.path}: area.params 提到清单里没有的旋钮 {pn}")

        # 黑盒声明与构建目标没人主动去读就等于没写，所以在这里查
        self.foreign_emit()
        self._check_targets()
        self._check_upstream()
        self._check_plugins_and_hooks()
        self._check_v03_keys()
        self._check_v2_keys()
        self.asic()

        # 检查号与级别写错了要当场报：写错一个号，那道门禁的覆盖就静默失效
        over = ip.get("diagnostics") or {}
        for key in diag.SUGAR:
            if key in over and not isinstance(over[key], list):
                raise Bad(f"{self.path}: diagnostics 的 {key} 是检查号列表")
        for code, lv in diag.flatten(over).items():
            if not diag.known(code):
                raise Bad(f"{self.path}: diagnostics 里不认识的检查号 {code}")
            if diag.level_of(lv) is None:
                raise Bad(f"{self.path}: {code} 的级别 {lv} 不认识，"
                          f"只有 {list(diag.Level.__members__)}")
        _, bad = diag.slang_flags([("包 ip.yaml", over)])
        if bad:
            raise Bad(f"XR-DIAG-001 {self.path}: slang 没有放宽 {bad} 的开关")

        # regmap 里出现的门控旋钮必须在 ip.yaml 声明过。档位旋钮写成
        # {名字: [档...]}，而定宽的档位写在 params，所以两边都认
        if self.regmap:
            known = {**feats, **params}
            for reg in self.regmap.get("regs", []) or []:
                fn = reg.get("feature")
                if isinstance(fn, dict):
                    fn = next(iter(fn), None)
                if fn and fn not in known:
                    raise Bad(f"regmap 的 {reg['name']} 挂了未声明的旋钮 {fn}")
            c = self.regmap.get("contract", {})
            ic = (ip.get("contract") or {}).get("ctrl", {})
            for k in ("aw", "dw"):
                if k in c and k in ic and c[k] != ic[k]:
                    raise Bad(f"regmap 与 ip.yaml 的 contract.{k} 不一致：{c[k]} vs {ic[k]}")

    def upstream_tests(self) -> list[dict]:
        """上游自带的测试台。接别人的核，最有说服力的是它自己的测试还过。

        `params` 是「测试台的参数名 -> 我们的旋钮名」，`fixed` 是写死的值。
        两者分开写，是因为测试台里的被测模块常常**不是**综合顶层那一个：SERV 的
        测试台测的是 `servant`，参数名与 `serv_rf_top` 对不上。混成一个键，
        「这是旋钮名还是字面值」就只能靠猜，猜错了不报错。
        """
        return list((self.ip.get("test") or {}).get("upstream") or [])

    def _check_upstream(self):
        for t in self.upstream_tests():
            unknown = set(t) - {"name", "files", "dut", "params", "fixed",
                                "plusargs", "expect", "timeout", "when", "task",
                                "default_only"}
            if unknown:
                raise Bad(f"{self.path}: test.upstream 有不认识的键 {sorted(unknown)}")
            if "default_only" in t and t["default_only"] is not None and not isinstance(t["default_only"], bool):
                raise Bad(f"{self.path}: test.upstream {t.get('name')} 的 default_only 必须是布尔值")
            if "task" in t:
                # 上游自己的测试脚本：退出码就是判据，测试台那几个键没有意义
                if extra := sorted(set(t) - {"name", "task", "timeout", "when", "default_only"}):
                    raise Bad(f"{self.path}: test.upstream {t.get('name')} 写了 task，"
                              f"就不能再写 {extra}")
                if t["task"] not in (self.ip.get("tasks") or {}):
                    raise Bad(f"{self.path}: test.upstream {t.get('name')} 指向任务 "
                              f"{t['task']}，tasks 里没有")
                continue
            for k in ("name", "files", "dut"):
                if not t.get(k):
                    raise Bad(f"{self.path}: test.upstream 的每一项都要写 {k}")
            for f in t["files"]:
                if self._check_files and not (self.root / f).is_file():
                    raise Bad(f"{self.path}: test.upstream {t['name']} "
                              f"列了树上没有的 {f}")

    def targets(self) -> dict[str, dict]:
        """怎么构建这个包。清单没写就按今天的规则推断。

        推断这件事本身没问题，**把推断藏在 CI 的 grep 里才有问题**：`rvdbg` 那种
        没有控制口的调试模块落进「regs」那一档，跑的是它根本没有的寄存器一致性测试。
        写出来之后，工具能答、CI 不必猜，而且写错了当场就报。
        """
        want = self.ip.get("targets")
        if want:
            return {k: dict(v or {}) for k, v in want.items()}
        return self._guess()

    def _guess(self) -> dict[str, dict]:
        """一个包可以有好几个目标：`uart` 既出寄存器组，也出扁平端口顶层。"""
        if self.is_library or self.is_target:
            return {"library": {"driver": "library"}}
        if self.is_assembly:
            return {"assembly": {"driver": "assembly"}}
        kinds = {e.get("kind") for e in self.ip.get("emit", []) or []}
        out: dict[str, dict] = {}
        if self.regmap:
            out["regs"] = {"driver": "regs"}
        if "verilog-flat" in kinds:
            out["flat"] = {"driver": "flat"}
        if "foreign" in kinds:
            out["foreign"] = {"driver": "foreign"}
        # 只出 BSV、既没有寄存器图也不扁平化的那一类：rvdbg 就是
        if not out and "bsv" in kinds:
            out["bsv"] = {"driver": "bsv"}
        return out or {"none": {"driver": "none"}}

    def _check_targets(self):
        want = self.ip.get("targets")
        if not want:
            return
        if not isinstance(want, dict) or not want:
            raise Bad(f"{self.path}: targets 是「名字 -> {{driver: …}}」的表")
        for name, t in want.items():
            t = t or {}
            unknown = set(t) - {"driver"}
            if unknown:
                raise Bad(f"{self.path}: 目标 {name} 有不认识的键 {sorted(unknown)}")
            d = t.get("driver")
            if d not in DRIVERS:
                raise Bad(f"{self.path}: 目标 {name} 的 driver={d} 不认识，"
                          f"只有 {sorted(DRIVERS)}")
            # 声明要对得上树上真有的东西，否则这句声明比猜还糟
            if d == "assembly" and not self.is_assembly:
                raise Bad(f"{self.path}: 目标 {name} 说自己是 assembly，但没有 instances")
            if d == "library" and not self.is_library:
                raise Bad(f"{self.path}: 目标 {name} 说自己是 library，但 kind 不是 library")
            if d == "regs" and not self.regmap:
                raise Bad(f"{self.path}: 目标 {name} 说自己是 regs，但没有 regmap.yaml")
            if d == "bsv" and not any(e.get("kind") == "bsv"
                                      for e in self.ip.get("emit", []) or []):
                raise Bad(f"{self.path}: 目标 {name} 说自己是 bsv，但 emit 里没有 bsv 段")
            if d == "flat" and not any(e.get("kind") == "verilog-flat"
                                       for e in self.ip.get("emit", []) or []):
                raise Bad(f"{self.path}: 目标 {name} 说自己是 flat，"
                          f"但 emit 里没有 verilog-flat 段")
            if d == "foreign" and not any(e.get("kind") == "foreign"
                                          for e in self.ip.get("emit", []) or []):
                raise Bad(f"{self.path}: 目标 {name} 说自己是 foreign，"
                          f"但 emit 里没有 foreign 段")

    def asic(self) -> dict | None:
        """`asic:` 段补齐默认值后的样子。只有要流片的包写它，没写返回 None。"""
        a = self.ip.get("asic")
        if a is None:
            return None
        if not isinstance(a, dict):
            raise Bad(f"{self.path}: asic 是一张表")
        unknown = set(a) - ASIC_KEYS
        if unknown:
            raise Bad(f"{self.path}: asic 有不认识的键 {sorted(unknown)}")
        out = {"core": a.get("core"), "top": a.get("top") or self.name.replace("-", "_"),
               "frame": a.get("frame", "none"), "mhz": a.get("mhz"),
               "flow": a.get("flow", "syn_sta"), "util": a.get("util"), "skip": a.get("skip") or [],
               "signoff": a.get("signoff"),
               "clock": a.get("clock"),
               "pads": a.get("pads") or [], "tie": a.get("tie") or {},
               "unused": a.get("unused") or []}
        # 交付别的包（一个黑盒、一颗现成的装配）时写 core；它得在 deps 里，CI 才取得到
        if out["core"] is not None and (not isinstance(out["core"], str)
                                        or out["core"] not in (self.ip.get("deps") or {})):
            raise Bad(f"{self.path}: asic.core 是交付的那个包，要写进 deps，收到 {out['core']!r}")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(out["top"])):
            raise Bad(f"{self.path}: asic.top 要是合法的 Verilog 名字，收到 {out['top']!r}")
        if out["frame"] not in ASIC_FRAMES:
            raise Bad(f"{self.path}: asic.frame 只有 {sorted(ASIC_FRAMES)}，收到 {out['frame']!r}")
        m = out["mhz"]
        if isinstance(m, bool) or not isinstance(m, (int, float)) or not 0 < m <= 2000:
            raise Bad(f"{self.path}: asic.mhz 要写目标主频（MHz，正数），收到 {m!r}")
        u = out["util"]
        if u is not None and (isinstance(u, bool) or not isinstance(u, (int, float)) or not 0.05 <= u <= 1):
            raise Bad(f"{self.path}: asic.util 是布图的利用率，0.05 到 1，不写用 ecc 的默认值，收到 {u!r}")
        sk = out["skip"]
        if not isinstance(sk, list) or any(x not in ASIC_SKIPS for x in sk):
            raise Bad(f"{self.path}: asic.skip 是要跳过的后端步骤，只能从 {list(ASIC_SKIPS)} 里挑，收到 {sk!r}")
        so = out["signoff"]
        if so is not None and not (isinstance(so, dict) and so and all(
                c in ASIC_CORNERS and isinstance(v, list) and v and all(x in ASIC_RC for x in v)
                for c, v in so.items())):
            raise Bad(f"{self.path}: asic.signoff 是时序分析要算的工艺角，单元库的角 {list(ASIC_CORNERS)} "
                      f"各配一列寄生参数的角 {list(ASIC_RC)}，不写是 ecc 默认的十三组，收到 {so!r}")
        if out["flow"] not in ASIC_FLOWS:
            raise Bad(f"{self.path}: asic.flow 是 ecc 的预设，只有 {list(ASIC_FLOWS)}，"
                      f"收到 {out['flow']!r}")
        if out["frame"] == "none":
            if out["pads"] or out["tie"] or out["unused"]:
                raise Bad(f"{self.path}: frame: none 时设计的端口原样当芯片端口，"
                          f"不写 pads、tie、unused")
        elif out["clock"] is not None:
            raise Bad(f"{self.path}: frame: mpc 的时钟固定叫 clock，不写 asic.clock")
        if not isinstance(out["pads"], list):
            raise Bad(f"{self.path}: asic.pads 是列表")
        for k, e in enumerate(out["pads"]):
            if isinstance(e, str):
                continue
            if not isinstance(e, dict) or set(e) - {"port", "in", "out", "oe", "at"}:
                raise Bad(f"{self.path}: asic.pads 第 {k + 1} 条只认 port、in、out、oe、at")
            if ("port" in e) == bool({"in", "out", "oe"} & set(e)):
                raise Bad(f"{self.path}: asic.pads 第 {k + 1} 条要么写 port，要么写三态组 in/out/oe")
            at = e.get("at")
            if at is not None and (isinstance(at, bool) or not isinstance(at, int) or at < 0):
                raise Bad(f"{self.path}: asic.pads 第 {k + 1} 条的 at 要是非负整数")
        if not isinstance(out["tie"], dict) or not isinstance(out["unused"], list):
            raise Bad(f"{self.path}: asic.tie 是「端口 -> 常量」的表，asic.unused 是端口列表")
        return out

    def foreign_emit(self) -> dict | None:
        """`kind: foreign` 的 emit 段。我们自己写的包没有这一段，返回 None。

        黑盒不解析源码，所以这份声明就是它的全部形状：对不上的地方只能在这里查出来。
        """
        for e in self.ip.get("emit", []) or []:
            if e.get("kind") != "foreign":
                continue
            unknown = set(e) - FOREIGN_KEYS
            if unknown:
                raise Bad(f"{self.path}: emit 的 foreign 段有不认识的键 {sorted(unknown)}")
            missing = [k for k in ("lang", "top", "rtl", "ports") if k not in e]
            if missing:
                raise Bad(f"{self.path}: emit 的 foreign 段缺 {missing}——"
                          f"少一项就接不上：顶层名与文件给源码闭包，ports 给端口到端点的对应")
            if e["lang"] not in LANGS:
                raise Bad(f"{self.path}: foreign 的 lang={e['lang']} 不认识")
            if e.get("unit", "file") not in UNITS:
                raise Bad(f"{self.path}: foreign 的 unit 只能是 {sorted(UNITS)}")
            # generate 的产物由息壤自己写出来，落盘之前它当然不在树上
            made = {g.get("out") for g in (e.get("generate") or [])}
            views = e.get("views") or {}
            if not isinstance(views, dict):
                raise Bad(f"{self.path}: foreign 的 views 要写成「视图: 覆盖」的表")
            if bad := sorted(set(views) - {"sim", "syn"}):
                raise Bad(f"XR-VIEW-001 {self.path}: 视图 {bad} 不认识。视图只有 rtl、sim、fpga、syn，"
                          f"rtl 是基础，直接写在 foreign 段上")
            for k in ("rtl", "sim"):
                if e.get(k) is not None:
                    self._srcs(e, e[k], k, made, need=True)
            for v, ov in views.items():
                if bad := sorted(set(ov) - VIEW_KEYS):
                    raise Bad(f"{self.path}: 视图 {v} 不认 {bad}，只有 {sorted(VIEW_KEYS)}")
                if bad := sorted(set(ov.get("replace") or []) - (VIEW_KEYS - {"replace"})):
                    raise Bad(f"{self.path}: 视图 {v} 的 replace 只能列 rtl、defines、includes，"
                              f"多了 {bad}")
                if "rtl" in ov:
                    self._srcs(e, ov["rtl"], f"views.{v}.rtl", made, need=False)
                self._defines(ov.get("defines"), f"views.{v}.defines")
            for p in e.get("receipt") or []:
                if not isinstance(p, dict) or not p.get("symbol") or set(p) - {"symbol", "expect"}:
                    raise Bad(f"{self.path}: receipt 的每一条写 symbol，可带 expect：{p}")
                if bad := sorted(set(p.get("expect") or {}) - EXPECT):
                    raise Bad(f"{self.path}: 探针 {p['symbol']} 的 expect 不认 {bad}，"
                              f"只有 {sorted(EXPECT)}")
                for ref in (p.get("expect") or {}).values():
                    m = PH.fullmatch(ref.strip()) if isinstance(ref, str) else None
                    if m and m.group(1) not in self.knobs():
                        raise Bad(f"{self.path}: 探针 {p['symbol']} 的期望引用了不存在的旋钮 "
                                  f"{m.group(1)}")
            for g in e.get("generate") or []:
                bad = set(g) - {"out", "from", "when", "set", "syntax",
                                "expose", "skip", "domain"}
                if bad or not g.get("out") or not g.get("from"):
                    raise Bad(f"{self.path}: generate 的条目要写 out 与 from，"
                              f"只认 out/from/when/set/syntax/expose/skip/domain"
                              f"（多了 {sorted(bad)}）")
                for sx in _syntaxes(g):
                    if sx not in FIND:
                        raise Bad(f"{self.path}: generate 的 syntax={sx} 不认识")
                for k in list(g.get("set") or {}) + list(g.get("when") or {}):
                    if k not in self.knobs():
                        raise Bad(f"{self.path}: generate 用了不存在的旋钮 {k}")
            if setup := e.get("setup"):
                if setup not in (self.ip.get("tasks") or {}):
                    raise Bad(f"{self.path}: foreign 的 setup 指向 {setup}，"
                              f"但 tasks 里没有这条")
            knobs = self.knobs()
            for pn, v in (e.get("params") or {}).items():
                if isinstance(v, str) and v not in knobs:
                    raise Bad(f"{self.path}: foreign 的参数 {pn} 投影到了不存在的旋钮 {v}")
            self._defines(e.get("defines"), "defines")
            for k in ("clock", "reset"):
                c = e.get(k)
                if c is not None and "port" not in c:
                    raise Bad(f"{self.path}: foreign 的 {k} 要写 port")
            r = e.get("reset") or {}
            if r.get("active") not in (None, "high", "low"):
                raise Bad(f"{self.path}: foreign 的 reset.active 只能是 high 或 low")
            for pt in e["ports"]:
                bad = set(pt) - PORT_KEYS
                if bad:
                    raise Bad(f"{self.path}: foreign 的 ports 有不认识的键 {sorted(bad)}")
                if "endpoint" not in pt or "kind" not in pt:
                    raise Bad(f"{self.path}: foreign 的 ports 每一项都要写 endpoint 与 kind")
                if pt["kind"] not in EP_KINDS:
                    raise Bad(f"{self.path}: foreign 的端点 {pt['endpoint']} "
                              f"kind={pt['kind']} 不认识，只有 {sorted(EP_KINDS)}")
                if pt["kind"] == "transaction" and not pt.get("profile"):
                    raise Bad(f"{self.path}: 事务端点 {pt['endpoint']} 要写 profile——"
                              f"外人不讲我们的契约，只讲 apb4 或 axi")
                if not pt.get("prefix") and not pt.get("map"):
                    raise Bad(f"{self.path}: 端点 {pt['endpoint']} 既没有 prefix 也没有 map，"
                              f"对不到它的端口上")
            return e
        return None

    def _check_dt(self, dt) -> None:
        if dt is None:
            return
        if not isinstance(dt, dict) or (bad := sorted(set(dt) - DT_KEYS)):
            raise Bad(f"{self.path}: dt 只认 {sorted(DT_KEYS)}" + (f"，多了 {bad}" if dt else ""))
        if not all(isinstance(c, str) for c in dt.get("compatible") or []):
            raise Bad(f"{self.path}: dt.compatible 是字符串列表")
        for p in dt.get("props") or []:
            if not isinstance(p, dict) or "name" not in p or set(p) - {"name", "value", "when"}:
                raise Bad(f"{self.path}: dt.props 每一条写 name，可带 value 与 when：{p}")
        s = dt.get("size")
        if isinstance(s, dict) and (set(s) - {"knob", "scale"} or "knob" not in s):
            raise Bad(f"{self.path}: dt.size 写整数，或 {{knob: 旋钮, scale: 倍数}}")

    def _srcs(self, e: dict, fs, what: str, made: set, need: bool) -> None:
        from xirang.core import sources
        if not isinstance(fs, list) or (need and not fs):
            raise Bad(f"{self.path}: foreign 的 {what} 是{'非空的' if need else ''}条目列表")
        for f in fs:
            try:
                k = sources.kind(f)
            except Bad as ex:
                raise Bad(f"{self.path}: foreign 的 {what}：{ex}") from None
            if isinstance(f, dict):
                for w in (f.get("when") or {}):
                    if w not in self.knobs():
                        raise Bad(f"{self.path}: foreign 的 {what} 里 "
                                  f"when 用了不存在的旋钮 {w}")
            if k not in ("path", "flist"):
                continue
            f = f if isinstance(f, str) else f[k]
            # 写了 setup 的，缺的文件是它要生成的：跑 setup 本身要先读得了清单
            if not self._check_files or f in made or e.get("setup") or (self.root / f).is_file():
                continue
            # 生成器类的上游：RTL 要先跑一遍对方的脚本才存在。
            # 报「树上没有」等于把人晾在那里，要说清先跑什么
            hint = ""
            if setup := e.get("setup"):
                hint = f"——它是生成物，先跑 `ran run {self.name} {setup}`"
            raise Bad(f"{self.path}: foreign 的 {what} 列了树上没有的 {f}{hint}")

    def _defines(self, d, what: str) -> None:
        if d is None or isinstance(d, list):
            return
        if not isinstance(d, dict):
            raise Bad(f"{self.path}: foreign 的 {what} 要写成列表或「宏: 旋钮」的表")
        knobs = self.knobs()
        for macro, src in d.items():
            if names := PH.findall(macro):
                for n in names:
                    if knobs.get(n, {}).get("type") != "choice":
                        raise Bad(f"XR-MACRO-001 {self.path}: 宏 {macro} 的占位符 {n} "
                                  f"要指向档位旋钮" + ("" if n in knobs else "，这个旋钮不存在"))
                continue
            if isinstance(src, dict) and "from" in src:
                k = src["from"]
                if set(src) - {"from", "map"} or not isinstance(src.get("map"), dict):
                    raise Bad(f"{self.path}: 宏 {macro} 的逐档映射写 from 与 map")
                if k not in knobs:
                    raise Bad(f"XR-MACRO-001 {self.path}: 宏 {macro} 映射的旋钮 {k} 不存在")
                dom = [True, False] if _isbool(knobs[k]) else knobs[k].get("values")
                if not dom:
                    raise Bad(f"XR-MACRO-001 {self.path}: 宏 {macro} 逐档映射要档位旋钮，{k} 不是")
                if miss := [v for v in dom if v not in src["map"]]:
                    raise Bad(f"XR-MACRO-002 {self.path}: 宏 {macro} 的逐档映射漏了 {miss}")
                continue
            if isinstance(src, dict):
                if set(src) - {"when"} or "when" not in src:
                    raise Bad(f"{self.path}: 宏 {macro} 的表里只认 when，或 from 加 map")
                src = src["when"]
                if src in knobs and not _isbool(knobs[src]):
                    raise Bad(f"{self.path}: 宏 {macro} 是开关宏，{src} 不是布尔旋钮")
            if isinstance(src, str) and src not in knobs:
                raise Bad(f"{self.path}: 宏 {macro} 投影到了不存在的旋钮 {src}")

    def bsv_emit(self) -> dict:
        """kind: bsv 的 emit 段。装配器要靠它知道 BSV 侧叫什么名字。"""
        for e in self.ip.get("emit", []) or []:
            if e.get("kind") == "bsv":
                missing = [k for k in ("package", "module", "config_type", "interface")
                           if k not in e]
                if missing:
                    raise Bad(f"{self.path}: emit 的 bsv 段缺 {missing}——"
                              f"装配器要靠它生成 import 与例化")
                extra = set(e) - {"kind", "package", "module", "config_type",
                                  "interface", "ctrl", "pins",
                                  "ctrl_slow", "slow_when"}
                if extra:
                    raise Bad(f"{self.path}: emit 的 bsv 段有不认识的键 "
                              f"{sorted(extra)}——写错的键会被默默忽略")
                # 会停顿的控制口要说清什么时候用它：写特性名是那个特性开着时，写 true 是一直用
                if ("ctrl_slow" in e) != ("slow_when" in e):
                    raise Bad(f"{self.path}: emit 的 ctrl_slow 与 slow_when 要成对出现"
                              f"——只给一个，选口的条件就没了")
                sw = e.get("slow_when")
                if "slow_when" in e and sw is not True and not (
                        isinstance(sw, str) and sw in (self.ip.get("features") or {})):
                    raise Bad(f"{self.path}: emit.slow_when 只能写 true 或这个包的特性名，"
                              f"写的是 {sw!r}")
                for s in e.get("pins") or []:
                    miss = [k for k in ("name", "type") if k not in s]
                    if miss:
                        raise Bad(f"{self.path}: emit.pins 的某一项缺 {miss}")
                return e
        raise Bad(f"{self.path}: 没有 kind: bsv 的 emit 段")

    def guards(self) -> list[dict]:
        """字段的条件取值域。

        像表单那样：选了 A，B 的可选项就跟着变。与 `constraints` 的分别是——
        约束是「不满足就报错」，守卫是「这些取值根本不提供」。矩阵因此不会去跑
        一个上游本来就不支持的组合，而不是跑了再红。

        每条守卫都要写 `why`：说不出为什么的限制，过两个月没人敢动它。
        """
        out = []
        for i, g in enumerate(self.ip.get("guards") or []):
            bad = set(g) - {"when", "narrow", "why"}
            if bad or not g.get("when") or not g.get("narrow"):
                raise Bad(f"{self.path}: guards[{i}] 要写 when 与 narrow，"
                          f"只认 when/narrow/why（多了 {sorted(bad)}）")
            if not g.get("why"):
                raise Bad(f"{self.path}: guards[{i}] 没写 why——"
                          f"说不出为什么的限制，过两个月没人敢动它")
            knobs = self.knobs()
            insts = {x["name"] for x in (self.ip.get("instances") or [])}
            for k in list(g["when"]) + list(g["narrow"]):
                # 点号键伸进子实例：装配管得着它装进来的那些包的旋钮，
                # 取值域归那个包管，这里只核到实例名为止
                head, dot, _ = k.partition(".")
                if dot and head not in insts:
                    raise Bad(f"{self.path}: guards[{i}] 的 {k} "
                              f"指向不存在的实例 {head}")
                if not dot and k not in knobs:
                    raise Bad(f"{self.path}: guards[{i}] 提到不存在的旋钮 {k}")
            for k, keep in g["narrow"].items():
                if "." in k:
                    if not isinstance(keep, list) or not keep:
                        raise Bad(f"{self.path}: guards[{i}] 的 narrow.{k} 要是非空列表")
                    continue
                if not isinstance(keep, list) or not keep:
                    raise Bad(f"{self.path}: guards[{i}] 的 narrow.{k} 要是非空列表")
                spec = knobs[k]
                dom = spec.get("values") or (
                    [True, False] if _isbool(spec) else None)
                lo, hi = (spec.get("range") or [None, None])[:2]
                extra = [v for v in keep
                         if (dom is not None and v not in dom)
                         or (dom is None and not isinstance(v, int))
                         or (lo is not None and not lo <= v <= hi)]
                if extra:
                    raise Bad(f"{self.path}: guards[{i}] 的 narrow.{k} 收窄到了"
                              f"取值域之外的 {extra}"
                              f"（域是 {dom or [lo, hi]}）")
            out.append(g)
        return out

    def constraints(self) -> list[dict]:
        """校验并规范化参数与特性交叉约束（then / expr）。"""
        from .constraints import validate_constraints

        insts = {x["name"] for x in (self.ip.get("instances") or []) if isinstance(x, dict) and "name" in x}
        return validate_constraints(self.path, self.ip.get("constraints"), self.knobs(), insts)

    def inherits(self) -> dict[str, dict]:
        """会沿实例树向下扩散的旋钮。键是旋钮名，值是它自己的声明。"""
        out = {}
        for k, spec in self.knobs().items():
            sc = spec.get("scope", "local")
            if sc not in ("local", "chip"):
                raise Bad(f"{self.path}: {k} 的 scope={sc} 只能是 local 或 chip")
            if spec.get("lock") and sc != "chip":
                raise Bad(f"{self.path}: {k} 写了 lock 却不是 chip 作用域——"
                          f"本地旋钮没有可锁的对象")
            if sc == "chip":
                out[k] = spec
        return out

    def chip(self) -> dict:
        """顶层给芯片级旋钮定的初值。只有装配能写——半路冒出来的全局变量
        正是 BitBake 那个「这个值谁定的答不出来」的坑。"""
        c = self.ip.get("chip") or {}
        if c and not self.is_assembly:
            raise Bad(f"{self.path}: 只有装配能写 chip——芯片级的事实由顶层定")
        return dict(c)

    def settled(self, ov: dict | None = None) -> dict:
        """默认值加上这一组覆盖，条件默认值也算进去。

        矩阵要的是「这个点实际会解出什么」，不是清单字面上的 default——
        cva6 的 MemTidWidth 在 32 位模板下是 4，照字面取 2 会把写缓冲多收窄一档。
        """
        knobs = self.knobs()
        vals = {k: v.get("default") for k, v in knobs.items()} | (ov or {})
        for _ in range(2):
            for k, spec in knobs.items():
                if k in (ov or {}):
                    continue
                for c in spec.get("when_default") or []:
                    if all(vals.get(a) == b for a, b in c["when"].items()):
                        vals[k] = c["value"]
                        break
        return vals

    def narrowed(self, vals: dict) -> dict[str, list]:
        """在这组取值下，哪些旋钮的取值域被收窄成了什么。`show` 与解析都读它。"""
        got: dict[str, list] = {}
        for g in self.guards():
            if all(vals.get(k) == v for k, v in g["when"].items()):
                for k, keep in g["narrow"].items():
                    got[k] = [v for v in got.get(k, keep) if v in keep]
        return got

    def offends(self, vals: dict) -> tuple[str, str] | None:
        """这组取值有没有踩到守卫。踩了就返回 (旋钮, 为什么)。"""
        for g in self.guards():
            if not all(vals.get(k) == v for k, v in g["when"].items()):
                continue
            for k, keep in g["narrow"].items():
                if k in vals and vals[k] not in keep:
                    return k, g["why"]
        return None

    def knobs(self) -> dict[str, dict]:
        """参数与特性合成一张表，层叠与求解都对着它做。

        存一份：`expose: all` 要扫上游的模板文件，而矩阵与守卫每个点都要问一次表。
        cva6 一百个旋钮、两百多个点，不存就是几分钟对几秒。
        """
        if (got := getattr(self, "_knobs", None)) is not None:
            return got
        out = {}
        for n, p in (self.ip.get("params") or {}).items():
            out[n] = {**p, "kind": "param", "type": p.get("type", "int")}
        for n, f in (self.ip.get("features") or {}).items():
            out[n] = {**f, "kind": "feature", "type": f.get("type", "bool")}
        # `generate.expose: all`：把上游那份常量文件本身当旋钮的来源。
        # 手抄一张映射表迟早与上游对不上，而上游加了字段我们也不会知道
        for n, spec in self._exposed().items():
            out.setdefault(n, spec)
        self._profiles(out)
        self._knobs = out
        return out

    def _profiles(self, out: dict) -> None:
        """上游那些现成配置不是另一种配置方式，只是一组默认值。

        把它们当成「选哪份文件」会长出两套语义：一套设字段，一套换文件，于是
        每个旋钮都要回答「我现在起不起作用」。一档只是一组默认值，就没有这个问题。
        """
        prof = self.ip.get("profiles") or {}
        if not prof:
            return
        bad = set(prof) - {"by", "sets"}
        by, sets = prof.get("by"), prof.get("sets") or {}
        if bad or by is None:
            raise Bad(f"{self.path}: profiles 要写 by 与 sets"
                      f"（多了 {sorted(bad)}）")
        if by not in out:
            raise Bad(f"{self.path}: profiles.by 指向不存在的旋钮 {by}")
        for name, vals in sets.items():
            if name not in (out[by].get("values") or []):
                raise Bad(f"{self.path}: 档位 {name} 不在 {by} 的取值域里")
            for k, v in vals.items():
                if k not in out:
                    if not self._check_files:
                        continue
                    raise Bad(f"{self.path}: 档位 {name} 设了不存在的旋钮 {k}")
                if v != out[k].get("default"):
                    out[k].setdefault("when_default", []).append(
                        {"when": {by: name}, "value": v})

    def _exposed(self) -> dict[str, dict]:
        """上游那几份模板各扫一遍。同一个常量在不同模板里取值不同时，
        它的默认值就是条件的——照搬先扫到的那份，等于把甲模板的值套给乙模板。
        cva6 就这么把 64 位那份的 MemTidWidth=2 套进了 32 位那份，
        而 32 位走的是 hpdcache，ID 位不够装写缓冲，展开当场 $fatal。
        """
        got: dict[str, list] = {}
        for e in self.ip.get("emit", []) or []:
            if e.get("kind") != "foreign":
                continue
            for g in e.get("generate") or []:
                if g.get("expose") != "all":
                    continue
                src = self.root / g.get("from", "")
                if not src.is_file():
                    continue
                skip = set(g.get("skip") or ())
                txt = src.read_text(encoding="utf-8")
                for sx in _syntaxes(g):
                    for name, raw in re.findall(FIND[sx], txt):
                        kind, default = _guess(raw)
                        if name in skip or kind is None:
                            continue   # 引用别的常量、表达式：认不出就不暴露
                        got.setdefault(name, []).append(
                            (g.get("when") or {}, kind, default,
                             g.get("domain") or {}))

        out: dict[str, dict] = {}
        for name, rows in got.items():
            _, kind, default, dom = rows[0]
            if kind == "enum" and name not in dom:
                continue
            spec = ({"type": "choice", "values": dom[name], "default": default,
                     "kind": "param"} if name in dom else
                    {"type": kind, "default": default,
                     "kind": "feature" if kind == "bool" else "param"})
            if alt := [(w, d) for w, _, d, _ in rows[1:] if d != default]:
                spec["when_default"] = [{"when": w, "value": d} for w, d in alt]
            out[name] = spec
        return out

    def _check_plugins_and_hooks(self) -> None:
        from xirang.core.ext import HOOK_EVENTS

        pls = self.ip.get("plugins")
        if pls is not None:
            if not isinstance(pls, list):
                raise Bad(f"{self.path}: plugins 应是列表")
            for p in pls:
                if isinstance(p, str):
                    continue
                if not isinstance(p, dict) or not p.get("use"):
                    raise Bad(f"XR-PLUG-001 {self.path}: plugins 条目需写字符串或带 use 的映射")
                if bad := set(p) - {"use", "when", "config"}:
                    raise Bad(f"XR-PLUG-001 {self.path}: plugins 有不认识的键 {sorted(bad)}")

        hks = self.ip.get("hooks")
        if hks is None:
            return
        if not isinstance(hks, dict):
            raise Bad(f"XR-PLUG-003 {self.path}: hooks 应是「事件名 -> 列表」的映射")
        tasks = self.ip.get("tasks") or {}
        for ev, items in hks.items():
            if ev not in HOOK_EVENTS:
                raise Bad(f"XR-PLUG-003 {self.path}: hooks 写了未知事件 {ev!r}，"
                          f"合法事件：{', '.join(HOOK_EVENTS)}")
            if not isinstance(items, list):
                raise Bad(f"XR-PLUG-003 {self.path}: hooks.{ev} 应是列表")
            for item in items:
                if isinstance(item, str):
                    if item not in tasks:
                        raise Bad(f"XR-PLUG-003 {self.path}: hooks.{ev} 指向不存在的任务 {item!r}")
                    continue
                if not isinstance(item, dict):
                    raise Bad(f"XR-PLUG-003 {self.path}: hooks.{ev} 的每一项需是任务名或映射")
                if bad := set(item) - {"task", "plugin", "when", "priority", "desc"}:
                    raise Bad(f"XR-PLUG-003 {self.path}: hooks.{ev} 有不认识的键 {sorted(bad)}")
                if not item.get("task") and not item.get("plugin"):
                    raise Bad(f"XR-PLUG-003 {self.path}: hooks.{ev} 需写 task 或 plugin")
                if item.get("task") and item["task"] not in tasks:
                    raise Bad(f"XR-PLUG-003 {self.path}: hooks.{ev} 指向不存在的任务 "
                              f"{item['task']!r}")

    def _check_v03_keys(self) -> None:
        """校验 v0.3 新增装配与依赖键：exports / segments / links / patch。"""
        ip = self.ip
        insts = {s.get("name") for s in (ip.get("instances") or []) if isinstance(s, dict)}
        if (exp := ip.get("exports")) is not None:
            if not isinstance(exp, (list, dict)):
                raise Bad(f"{self.path}: exports 应是列表或映射")
            items = exp if isinstance(exp, list) else (exp.get("pins") or [])
            if isinstance(exp, dict):
                if bad := set(exp) - {"pins", "tie", "unused"}:
                    raise Bad(f"{self.path}: exports 有不认识的键 {sorted(bad)}")
            for idx, item in enumerate(items):
                if isinstance(item, str):
                    continue
                if not isinstance(item, dict) or "from" not in item:
                    raise Bad(f"{self.path}: exports[{idx}] 需写引脚引用或带 from 的映射")
                if bad := set(item) - {"from", "as", "remap", "when", "desc"}:
                    raise Bad(f"{self.path}: exports[{idx}] 有不认识的键 {sorted(bad)}")
                if "remap" in item and not isinstance(item["remap"], dict):
                    raise Bad(f"{self.path}: exports[{idx}].remap 应是「原信号 -> 新信号」映射")
        if (segs := ip.get("segments")) is not None:
            if not isinstance(segs, dict) or not segs:
                raise Bad(f"{self.path}: segments 应是非空「段名 -> 段配置」映射")
            for sname, sspec in segs.items():
                if not isinstance(sspec, dict):
                    raise Bad(f"{self.path}: segments.{sname} 应是映射")
                if bad := set(sspec) - {"bus", "clock", "aw", "dw", "instances", "parent", "timeout"}:
                    raise Bad(f"{self.path}: segments.{sname} 有不认识的键 {sorted(bad)}")
                for iname in sspec.get("instances") or []:
                    if insts and iname not in insts:
                        raise Bad(f"{self.path}: segments.{sname} 引用了不存在的实例 {iname}")
        if (lnks := ip.get("links")) is not None:
            if not isinstance(lnks, list):
                raise Bad(f"{self.path}: links 应是列表")
            for idx, lnk in enumerate(lnks):
                if not isinstance(lnk, dict) or "from" not in lnk or "to" not in lnk:
                    raise Bad(f"{self.path}: links[{idx}] 需写 from 与 to")
                if bad := set(lnk) - {"from", "to", "kind", "cdc", "width", "bridge", "downgrade", "timeout", "desc", "allow"}:
                    raise Bad(f"{self.path}: links[{idx}] 有不认识的键 {sorted(bad)}")
        if (pat := ip.get("patch")) is not None:
            if not isinstance(pat, dict):
                raise Bad(f"{self.path}: patch 应是「包名 -> 来源覆盖」映射")
        if (frags := ip.get("fragments")) is not None:
            if not isinstance(frags, dict) or any(not isinstance(v, dict) for v in frags.values()):
                raise Bad(f"{self.path}: fragments 应是「片段名 -> 旋钮映射」")
        if (po := ip.get("pinout")) is not None:
            if not isinstance(po, dict):
                raise Bad(f"{self.path}: pinout 应是映射")

    def _check_v2_keys(self) -> None:
        """校验 xrspec v2.0 能力插座、核档位、组合签名与目标标定键。"""
        ip = self.ip
        for k in ("provides", "requires"):
            if (v := ip.get(k)) is not None and not isinstance(v, list):
                raise Bad(f"{self.path}: {k} 应是能力字符串列表")
        for k in ("dev_deps", "providers", "cost_basis", "fabric", "sched", "noc"):
            if (v := ip.get(k)) is not None and not isinstance(v, dict):
                raise Bad(f"{self.path}: {k} 应是映射表")
        if (sock := ip.get("socket")) is not None:
            if not isinstance(sock, dict):
                raise Bad(f"{self.path}: socket 应是映射表")
            if sock.get("kind") == "core" and (tier := sock.get("tier")) not in (None, "M", "A", "S"):
                raise Bad(f"{self.path}: CoreSocket tier={tier!r} 只能是 M、A 或 S")

    def fragments(self) -> dict[str, dict]:
        return {k: dict(v) for k, v in (self.ip.get("fragments") or {}).items()}

    def pinout(self) -> dict:
        return dict(self.ip.get("pinout") or {})

    def plugins(self) -> list:
        return list(self.ip.get("plugins") or [])

    def hooks(self, event: str | None = None):
        hks = self.ip.get("hooks") or {}
        if event is None:
            return dict(hks)
        return list(hks.get(event) or [])
