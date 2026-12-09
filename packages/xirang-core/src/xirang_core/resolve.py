"""层叠与约束求解。

层叠六层，取值高层压低层；约束横切所有层，它不是"更高的一层"，
而是另一种来历——面板必须把"被上层覆盖"和"被约束强制"分开显示，
否则用户会以为是自己写错了。

钩子不参与这里：它们只能往下游加产物，改不了取值。这条纪律不是洁癖，
是面板的前提——值一旦可能来自某次探测，"谁定的"就答不了。
"""
import pathlib

from .manifest import Bad, Pkg, where
from .model import Candidate, Instance, Resolved, Value
from .profile import expand_pin_profile
from .when import match_when


class Cascade:
    """一个实例的层叠：按层收集候选，最后挑最高层。"""

    def __init__(self, knobs: dict[str, dict]):
        self.knobs = knobs
        self.cand: dict[str, list[Candidate]] = {k: [] for k in knobs}

    def offer(self, layer: str, values: dict, origin_of):
        """values 的值可以是裸值，也可以是 (值, 来源) —— 后者用于祖先传下来的覆盖。"""
        for k, v in (values or {}).items():
            if k not in self.cand:
                raise Bad(f"{origin_of(k)}: 没有名为 {k} 的旋钮")
            if isinstance(v, tuple) and len(v) == 2 and isinstance(v[1], str):
                val, org = v
            else:
                val, org = v, origin_of(k)
            self.cand[k].append(Candidate(layer, val, org))

    def settle(self) -> dict[str, Value]:
        from .model import LAYERS
        out = {}
        for k, cs in self.cand.items():
            cs = sorted(cs, key=lambda c: LAYERS.index(c.layer))
            if not cs:
                raise Bad(f"旋钮 {k} 没有任何取值，连默认值都没有")
            out[k] = Value(name=k, value=cs[-1].value, winner=cs[-1], shadowed=cs[:-1])
        return out


def _check_domain(knobs, vals):
    for k, v in vals.items():
        spec = knobs[k]
        if spec["type"] == "bool" and not isinstance(v.value, bool):
            raise Bad(f"{k} 应是布尔，得到 {v.value!r}（来自 {v.winner.origin}）")
        if spec["type"] == "choice" and v.value not in spec["values"]:
            raise Bad(f"{k}={v.value!r} 不在 {spec['values']}（来自 {v.winner.origin}）")
        if spec["type"] == "int":
            if not isinstance(v.value, int):
                raise Bad(f"{k} 应是整数，得到 {v.value!r}（来自 {v.winner.origin}）")
            r = spec.get("range")
            if r and not (r[0] <= v.value <= r[1]):
                raise Bad(f"{k}={v.value} 超出 range {r}（来自 {v.winner.origin}）")


def _apply_constraints(pkg: Pkg, knobs, vals):
    """kconfig 的 depends on + 我们的 constraints。

    与 kconfig 不同的是：约束不满足时**报错**，不像 select 那样硬开一个
    依赖没满足的符号。select 是 kconfig 公认最烂的部分，不借。
    """
    # depends：依赖关掉，自己也必须关。这一条会改值，且要标成"被强制"。
    changed = True
    rounds = 0
    while changed:
        changed = False
        rounds += 1
        if rounds > len(knobs) + 2:
            raise Bad("约束求解不收敛，检查 depends 是否成环")
        for k, spec in knobs.items():
            if spec["type"] != "bool":
                continue
            for dep in spec.get("depends", []) or []:
                if vals[dep].value is False and vals[k].value is not False:
                    if vals[k].winner.layer in ("instance", "cli"):
                        raise Bad(
                            f"{k} 依赖 {dep}，但 {dep} 是关的；"
                            f"而 {k} 是在 {vals[k].winner.origin} 显式打开的。"
                            f"要么打开 {dep}，要么别开 {k}")
                    vals[k].value = False
                    vals[k].forced_by = f"depends on {dep}"
                    changed = True

    # 条件默认值：上游哪份模板当选，这个字段的默认就取哪份的。用户自己点过的不动
    for k, spec in knobs.items():
        if vals[k].winner.layer != "bsv-default":
            continue
        for c in spec.get("when_default") or []:
            if match_when(c["when"], vals, missing_ok=True):
                vals[k].value = c["value"]
                vals[k].forced_by = f"模板默认：{c['when']}"
                break

    # 守卫与 depends 同一个规矩：用户自己点的报错，默认带出来的就地修正。
    # 只说了「按 32 位来」的人不该被一个他没提过的浮点字段拦住
    for _ in range(len(pkg.guards()) + 1):
        hit = pkg.offends({k: v.value for k, v in vals.items()})
        if hit is None:
            break
        knob, why = hit
        if vals[knob].winner.layer in ("instance", "cli"):
            raise Bad(f"{knob}={vals[knob].value} 被守卫排除了：{why}")
        keep = [v for g in pkg.guards()
                if match_when(g["when"], vals, missing_ok=True)
                for v in g["narrow"].get(knob, [])]
        vals[knob].value = keep[0]
        vals[knob].forced_by = f"guard: {why}"
    else:
        raise Bad("守卫求解不收敛，检查 guards 的 when 与 narrow 是否互相成环")
    for c in pkg.ip.get("constraints", []) or []:
        when, then = c.get("when", {}), c.get("then", {})
        if match_when(when, vals, missing_ok=True):
            for k, v in then.items():
                if k in vals and vals[k].value != v:
                    raise Bad(c.get("msg") or
                              f"约束不满足：{when} 要求 {k}={v}，实际是 {vals[k].value}")


def resolve_pkg(pkg: Pkg, overrides: dict, override_origin: str,
                pdk: dict | None = None, cli: dict | None = None,
                ws=None, inherit: dict | None = None,
                fragment: dict | None = None) -> dict[str, Value]:
    """ws 只按鸭子类型收：要 knobs(包名) 与 origin(键)。core 不认识工作区那个包，
    认识了层次就倒过来了。"""
    knobs = pkg.knobs()
    c = Cascade(knobs)
    # 1 bsv-default：本版由 ip.yaml 的 default 代表（结构仍由 BSV 类型权威）
    c.offer("bsv-default", {k: v.get("default") for k, v in knobs.items()
                            if v.get("default") is not None},
            lambda k: f"{pkg.path} (default)")
    # 1.5 inherit：祖先扩散下来的芯片级取值。输给后代自己写的，赢过包默认
    mine = pkg.inherits()
    if inherit:
        c.offer("inherit", {k: v for k, v in inherit.items() if k in mine},
                lambda k: f"{(inherit or {}).get('__from__', '顶层')} (chip)")
    # 2 pdk：工艺事实。只覆盖同名旋钮，通常为空。
    if pdk:
        c.offer("pdk", {k: v for k, v in pdk.items() if k in knobs},
                lambda k: "pdk/ics55")
    # 3 ip-default 与 1 同源，本版合并
    # 4 workspace：这次流片自己的默认值。压得过 IP 的默认，压不过实例与命令行
    if ws:
        c.offer("workspace", ws.knobs(pkg.name),
                lambda k: ws.origin(f"{pkg.name}.{k}"))
    if fragment:
        c.offer("fragment", fragment, lambda k: "<fragment>")
    # 5 instance
    c.offer("instance", overrides, lambda k: override_origin)
    # 6 cli
    if cli:
        c.offer("cli", {k: v for k, v in cli.items()
                        if k in knobs and not k.startswith("chip.")}, lambda k: "<cli>")

    vals = c.settle()
    # 锁住的芯片级旋钮不许就近覆盖，而且要说清是谁在锁
    for k, spec in mine.items():
        if spec.get("lock") and inherit and k in inherit \
                and vals[k].winner.layer not in ("bsv-default", "inherit"):
            raise Bad(f"{k} 是锁住的芯片级旋钮，只能是 {inherit[k]}，"
                      f"不能在 {vals[k].winner.origin} 单独写成 {vals[k].value}")
    for k, spec in mine.items():
        if spec.get("lock") and inherit and k in inherit:
            vals[k].value = inherit[k]
            vals[k].forced_by = "chip lock"
    _check_domain(knobs, vals)
    _apply_constraints(pkg, knobs, vals)
    _check_domain(knobs, vals)
    return vals


def _tagged(v) -> bool:
    return isinstance(v, tuple) and len(v) == 2 and isinstance(v[1], str)


def _find_pkg(name: str, search: list[pathlib.Path]) -> Pkg:
    for d in search:
        p = d / name
        if (p / "ip.yaml").exists():
            return Pkg(p)
    raise Bad(f"找不到包 {name}，搜索路径 {[str(s) for s in search]}")


def resolve(top: str, search: list[pathlib.Path],
            pdk: dict | None = None, cli: dict | None = None,
            ws=None, over: dict | None = None, over_from: str = "<覆盖>",
            fragments: tuple[str, ...] | list[str] = ()) -> Resolved:
    """解出一颗装配。

    `over` 是从根往下的点号键覆盖（`{"cpu.mul": False}`），像写在根之上的
    又一层 `with:`，赢过实例自己的；装配矩阵的每一点就是这么进层叠的。
    """
    root = _find_pkg(top, search)
    bus = root.ip.get("bus", "apb4")
    seed = root.chip()
    frag_pool = {}
    if ws is not None:
        ws_frags = ws.effective_fragments() if hasattr(ws, "effective_fragments") else getattr(ws, "fragments", {})
        frag_pool.update(ws_frags or {})
    frag_pool.update(root.fragments())
    frag_flat: dict[str, tuple[object, str]] = {}
    for fname in fragments or ():
        if fname not in frag_pool:
            raise Bad(f"找不到配置片段 {fname!r}")
        for fk, fv in frag_pool[fname].items():
            if fk.startswith("chip."):
                seed[fk[5:]] = fv
            else:
                frag_flat[fk] = (fv, f"fragment:{fname}")
    for k, v in (cli or {}).items():
        if k.startswith("chip."):
            seed[k[5:]] = v
    seed["__from__"] = f"{root.name} 的 chip"
    if over and not root.is_assembly:
        raise Bad(f"{top} 不是装配，点号键覆盖无处可落：{sorted(over)}")
    if not root.is_assembly:
        # 叶子当成「只有一个实例的装配」。不这么做，面板与四个导出对单个 IP
        # 全都打不开——而第三方要的正是单个 IP，不是整颗 SoC。
        # 叶子不进地址图（addr 留空）：它还没有被放到任何一张地址空间里。
        leaf_frag = {}
        for fk, fv in frag_flat.items():
            if "." not in fk:
                leaf_frag[fk] = fv
            elif fk.startswith(f"{root.name}."):
                leaf_frag[fk.partition(".")[2]] = fv
        vals = resolve_pkg(root, {}, f"{root.path} (default)", pdk, cli, ws,
                            inherit=seed, fragment=leaf_frag)
        return Resolved(top=top, bus=bus,
                        instances=[Instance(name=top, of=top, values=vals, bus=bus)])

    def _split(with_: dict, org: str) -> tuple[dict, dict]:
        """把 with 拆成「自己的」与「后代的」，两边都带上来源。

        后代那份要一路传下去，所以来源必须跟着走——否则面板会把祖先写的值
        算在直接父层头上。
        """
        own, desc = {}, {}
        for k, v in (with_ or {}).items():
            if "." in k:
                head, _, rest = k.partition(".")
                desc.setdefault(head, {})[rest] = (v, org) if not _tagged(v) else v
            else:
                own[k] = (v, org) if not _tagged(v) else v
        return own, desc

    def build(pkg: Pkg, depth: int, inherited: dict | None = None,
              flow: dict | None = None, frag_in: dict | None = None) -> list[Instance]:
        out = []
        inherited = inherited or {}
        frag_in = frag_in or {}
        flow = flow if flow is not None else seed
        names = {s.get("name") for s in pkg.ip.get("instances", []) or []}
        if stray := sorted(set(inherited) - names):
            raise Bad(f"{pkg.name} 没有实例 {stray}：点号键落不到实例上")
        ctx_here = {k: v for k, v in flow.items() if k != "__from__"}
        for spec in pkg.ip.get("instances", []) or []:
            if (w := spec.get("when")) is not None and not match_when(w, ctx_here):
                continue
            sub = _find_pkg(spec["of"], search)
            if sub.is_library or sub.is_target:
                raise Bad(f"{spec['name']} 例化了库包或目标包 {spec['of']}——"
                          f"仅贡献源码或物理目标，不会被例化")
            origin = where(pkg.ip, "instances", pkg.path)
            own, desc = _split(spec.get("with", {}), origin)
            # 祖先传下来的覆盖优先于本层的 with——它来自更高的层，且自带来源
            anc_own, anc_desc = _split(inherited.get(spec["name"], {}), origin)
            for k, v in anc_desc.items():
                desc.setdefault(k, {}).update(v)
            own.update(anc_own)
            pin_modes: list[str] = []
            raw_prof = own.pop("pinProfile", None)
            if raw_prof is not None:
                prof_val = raw_prof[0] if _tagged(raw_prof) else raw_prof
                masks, pin_modes = expand_pin_profile(prof_val)
                sub_knobs = sub.knobs()
                for mk, mv in masks.items():
                    if mk in sub_knobs:
                        own.setdefault(mk, (mv, f"{origin} (pinProfile)"))
                if masks.get("adcMask") and "adc" in sub_knobs:
                    own.setdefault("adc", (True, f"{origin} (pinProfile)"))
                if masks.get("dacMask") and "dac" in sub_knobs:
                    own.setdefault("dac", (True, f"{origin} (pinProfile)"))
            frag_own, frag_desc = _split(frag_in.get(spec["name"], {}), "<fragment>")
            vals = resolve_pkg(sub, own, origin, pdk, cli, ws, inherit=flow,
                               fragment=frag_own)
            # 没有控制口的实例（核）不进地址图。它的 regmap 描述的是自己的
            # CSR 空间，跟片上地址空间没有关系——照搬那个 base 会让两个核
            # 「重叠」在 0 地址上。
            shape = ((sub.ip.get("contract") or {}).get("ctrl") or {}).get(
                "shape", "flat")
            if shape == "none":
                addr = spec.get("addr")
                size = None
                if addr is not None:
                    raise Bad(f"{spec['name']} 的包没有控制口，不该给它地址")
            else:
                addr = spec.get("addr")
                if addr is None and sub.regmap:
                    addr = sub.regmap.get("base")
                size = sub.regmap.get("size") if sub.regmap else None
            raw_pins = spec.get("pins") or {}
            pin_map = {str(k): str(v) for k, v in raw_pins.items()} if isinstance(raw_pins, dict) else {}
            inst = Instance(name=spec["name"], of=spec["of"], values=vals,
                            addr=int(str(addr), 0) if addr is not None else None,
                            ctrl=bool(spec.get("ctrl", True)),
                            size=int(str(size), 0) if size is not None else None,
                            bus=spec.get("bus", bus),
                            space=str(spec.get("space", "mmio")),
                            bar=spec.get("bar"),
                            bdf=spec.get("bdf"),
                            pin_map=pin_map,
                            pin_modes=pin_modes)
            if sub.is_assembly:
                # 这一层解出来的芯片级取值接着往下扩散，就近生效
                down = dict(flow)
                down.update({k: vals[k].value for k in sub.inherits()
                             if k in vals})
                down["__from__"] = spec["name"]
                inst.children = build(sub, depth + 1, desc, down, frag_desc)
            elif desc or frag_desc:
                raise Bad(f"{spec['name']} 不是装配，配不了后代：{sorted(set(desc) | set(frag_desc))}")
            out.append(inst)
        return out

    top_down: dict = {}
    for k, v in (over or {}).items():
        head, dot, rest = k.partition(".")
        if not dot:
            raise Bad(f"{top}：覆盖 {k} 要写成 实例.旋钮")
        top_down.setdefault(head, {})[rest] = (v, over_from)
    frag_down: dict = {}
    for k, v in frag_flat.items():
        head, dot, rest = k.partition(".")
        if not dot:
            raise Bad(f"{top}：片段覆盖 {k} 要写成 实例.旋钮")
        frag_down.setdefault(head, {})[rest] = v
    insts = build(root, 0, top_down, frag_in=frag_down)
    _check_addr(insts)
    _check_guards(root, insts, search)
    return Resolved(top=top, bus=bus, instances=insts)


def _check_guards(root: Pkg, insts: list[Instance], search):
    """装配的守卫跨包生效：每一层都拿自己的那条尺，去量它装进来的那些实例。

    子包管得了自己的字段，管不了「这个 CPU 配成 32 位时那个总线桥只能是某几档」——
    那是装配才知道的事。所以点号键在这里落地，而且递归，装配套装配一样有效。
    """
    def rec(pkg: Pkg, here: list[Instance]):
        if pkg.guards():
            cell = {f"{i.name}.{k}": v for i in here for k, v in i.values.items()}
            # 与包内守卫同一个规矩：默认带出来的就地修正，写进 with: 的报错
            for _ in range(len(pkg.guards()) + 1):
                hit = pkg.offends({k: v.value for k, v in cell.items()})
                if hit is None:
                    break
                key, why = hit
                if cell[key].winner.layer in ("instance", "cli"):
                    raise Bad(f"{pkg.name}：{key}={cell[key].value} "
                              f"被守卫排除了：{why}")
                keep = [v for g in pkg.guards()
                        if all(a in cell and cell[a].value == b
                               for a, b in g["when"].items())
                        for v in g["narrow"].get(key, [])]
                cell[key].value = keep[0]
                cell[key].forced_by = f"guard: {why}"
            else:
                raise Bad(f"{pkg.name}：守卫求解不收敛，检查 guards 是否互相成环")
        for i in here:
            if i.children:
                rec(_find_pkg(i.of, search), i.children)
    rec(root, insts)


def _check_addr(insts: list[Instance]):
    """地址重叠按 (space, bar) 在展开期报错，不留到仿真。"""
    by_space: dict[tuple[str, int | None], list[tuple[int, int, str]]] = {}
    for i in insts:
        if i.addr is None:
            continue
        by_space.setdefault((i.space, i.bar), []).append((i.addr, i.addr + (i.size or 0), i.name))
    for (space, _bar), spans in by_space.items():
        spans.sort()
        for (a0, a1, n0), (b0, b1, n1) in zip(spans, spans[1:]):
            if b0 < a1:
                raise Bad(f"地址重叠（{space}）：{n0} [{a0:#x},{a1:#x}) 与 {n1} [{b0:#x},{b1:#x})")
