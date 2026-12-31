"""装配：由 instances 段生成顶层 BSV。

判据是装配包里**零自有 RTL**——生成器只要还需要一句手写胶水，就说明 schema
缺字段，该补的是字段，不是把胶水塞进仓里。

译码用 `xbar` 的 `mkFabric`（编译期完全展开），总线绑定用 `amba` 的
`mkApb4Bind`，**整颗 SoC 只有一个绑定器**，而不是每个 IP 各带一个。

实例声明的 `RegManager` 子接口是**发起口**：核要取指与访存、DMA 要搬数据。
它们不接到顶层，而是接进 `mkXbar` 与外部总线一起排队。
"""
import pathlib

from xirang.back import sv
from xirang.core.manifest import Bad, Pkg, slow_ctrl
from xirang.core.model import Resolved
from xirang.core.when import match_when
from xirang.gen import bvi, foreign
from xirang.gen.padring_emit import emit_adapter_bsv
from xirang.gen.segments import validate_segments
from xirang.gen.wrap import all_buses, bus_pins_type, sub_targs

MANAGER = "RegManager"
TARGET = "RegTarget"


def _lit(v) -> str:
    if isinstance(v, bool):
        return "True" if v else "False"
    if isinstance(v, int):
        return str(v)
    return f'"{v}"'


def _raw_expr(s: str) -> bool:
    return any(op in s for op in ("&&", "||", " ? ", " + ", " - "))


def _flatten_leaf_instances(instances, prefix: str = "", base_addr: int = 0):
    from xirang.core.model import Instance
    for inst in instances:
        eff_name = f"{prefix}_{inst.name}" if prefix else inst.name
        eff_addr = (base_addr + inst.addr) if inst.addr is not None else (base_addr if prefix else None)
        if inst.children:
            yield from _flatten_leaf_instances(inst.children, eff_name, eff_addr or 0)
        else:
            yield Instance(
                name=eff_name,
                of=inst.of,
                values=inst.values,
                addr=eff_addr,
                bus=inst.bus,
                space=inst.space,
                bar=inst.bar,
                bdf=inst.bdf,
                children=[],
            )


def assemble(res: Resolved, pkgs: dict[str, Pkg], top_module: str, *,
             foreign_ports: dict[str, dict] | None = None) -> str:
    txt, _, _ = assemble_bundle(res, pkgs, top_module, foreign_ports=foreign_ports)
    return txt


def assemble_bundle(res: Resolved, pkgs: dict[str, Pkg], top_module: str, *,
                    foreign_ports: dict[str, dict] | None = None,
                    extra_fabric: dict[str, str] | None = None,
                    fabric_note: str | None = None,
                    ) -> tuple[str, dict[str, str], list[pathlib.Path]]:
    # none：片外没有总线口，片上总线只由片内的发起方驱动（无核交换机靠 SPI 从口桥管理）
    buses = all_buses()
    neutral_bus = res.bus == "neutral"
    ext = res.bus not in ("none", "neutral")
    if ext and res.bus not in buses:
        raise Bad(f"本版装配只支持 {sorted(buses)}、neutral 与 none，收到 {res.bus}")
    bus = buses.get(res.bus)
    root = pkgs[res.top]
    seg_plan = validate_segments(root, res, pkgs)
    ctrl = (root.ip.get("contract") or {}).get("ctrl") or {}
    aw, dw = ctrl.get("aw", 32), ctrl.get("dw", 32)
    hexw = (aw + 3) // 4
    is_v03 = str(root.ip.get("spec", "")) == "0.3"

    # 汇总装配及各实例旋钮供条件判断使用
    when_ctx: dict[str, object] = dict(root.chip())
    for inst in _flatten_leaf_instances(res.instances):
        for k, v in inst.values.items():
            when_ctx[f"{inst.name}.{k}"] = v.value

    imports, decls, devs, pins_if, pins_impl = [], [], [], [], []
    extra_bsv: dict[str, str] = {}
    foreign_rtl: list[pathlib.Path] = []
    # 会停顿的设备走另一条向量。中断号照实例次序单记一份：设备分了两条向量，
    # 位号就不能再靠 devs 的下标了。
    slows, irqs = [], []
    multi_irq = False
    # 装配里接过的子接口不能再往顶层透传：一个 always_enabled 方法
    # 既被片内规则调、又从顶层露出去，就是两个调用方，冲突。
    wired = set()
    # pipe 接掉的发起口不再进仲裁器：它已经被目标吃掉，真正上总线的是
    # 目标自己的下游口。
    piped = set()
    for c in root.ip.get("pipe") or []:
        bits = str(c.get("manager") or "").split(".")
        if len(bits) == 2:
            piped.add((bits[0], bits[1]))
    for c in root.ip.get("connect") or []:
        for side in ("to", "from"):
            bits = str(c.get(side) or "").split(".")
            if len(bits) >= 2:
                wired.add((bits[0], bits[1]))
    irq_if, irq_impl, irq_decl, mgrs = [], [], [], []
    seen = set()
    k = ks = 0
    inst_pins: dict[tuple[str, str], tuple[str, str]] = {}

    for inst in _flatten_leaf_instances(res.instances):
        p = pkgs[inst.of]
        if p.foreign_emit() is not None and not any(
                e.get("kind") == "bsv" for e in p.ip.get("emit", []) or []):
            fe = p.foreign_emit()
            knobs = foreign.knobs_of(inst.values)
            fsrc = foreign.sources(p, "syn", knobs)
            for f in fsrc.files:
                if f not in foreign_rtl:
                    foreign_rtl.append(f)
            ports = (foreign_ports or {}).get(inst.name) or (foreign_ports or {}).get(p.name)
            if ports is None:
                elab = sv.elaborate(
                    fsrc.files, fe["top"], foreign.numeric(p, inst.values),
                    foreign.defines(p, inst.values, "syn"),
                    foreign.includes(p, "syn", knobs),
                    libdirs=fsrc.libdirs,
                )
                if elab is None or elab.errs:
                    raise Bad(f"XR-FGN-003 黑盒 {inst.name}({p.name}) 在装配中展开失败或未装 pyslang")
                ports = elab.ports
            bvi_txt, eps = bvi.generate(p.name, fe, ports, foreign.numeric(p, inst.values))
            bpkg, bmod, bifc = bvi.names(p.name)
            extra_bsv[f"{bpkg}.bsv"] = bvi_txt
            if bpkg not in seen:
                imports.append(f"import {bpkg}::*;")
                seen.add(bpkg)
            profs = bvi.all_profiles()
            for ep in eps:
                if ep.profile in profs and profs[ep.profile].pkg not in seen:
                    imports.append(f"import {profs[ep.profile].pkg}::*;")
                    seen.add(profs[ep.profile].pkg)
            decls.append(f"  {bifc} {inst.name} <- {bmod};")
            for ep in eps:
                ep_attr = bvi.ident(ep.name)
                if ep.kind == "transaction" and ep.role == "manager" and ep.profile in profs:
                    pf = profs[ep.profile]
                    mgr_name = f"{inst.name}_{ep_attr}_mgr"
                    decls.append(f"  RegManager#(32, 32) {mgr_name} <- {pf.adapter}("
                                 f"{ep_attr}View({inst.name}.{ep_attr}));")
                    if (inst.name, ep_attr) not in piped:
                        mgrs.append(mgr_name)
                elif ep.kind == "transaction" and ep.role == "target" and ep.profile in profs and inst.addr is not None:
                    pf = profs[ep.profile]
                    tgt_name = f"{inst.name}_{ep_attr}_tgt"
                    span = inst.size or 0x1000
                    decls.append(f"  RegTarget#(32, 32) {tgt_name} <- {pf.adapter}("
                                 f"{ep_attr}View({inst.name}.{ep_attr}));")
                    slows.append(f"  slowv[{ks}] = slowDevice({aw}'h{inst.addr:0{hexw}X}, "
                                 f"{aw}'h{span:0{hexw}X}, {tgt_name}, tagged Invalid);")
                    irqs.append("False")
                    ks += 1
                elif ep.kind == "physical":
                    inst_pins[(inst.name, ep_attr)] = (
                        f"{bvi.camel(p.name)}{bvi.camel(ep.name)}",
                        f"{inst.name}.{ep_attr}",
                    )
            continue

        e = p.bsv_emit()
        if e["package"] not in seen:
            imports.append(f"import {e['package']}::*;")
            seen.add(e["package"])
        knobs = p.knobs()
        args = ", ".join(f"{n}: {_lit(inst.values[n].value)}"
                         for n in knobs if knobs[n]["kind"] == "feature")
        nums = [str(inst.values[n].value) for n in knobs
                if knobs[n]["kind"] == "param"]
        # IP 按它自己声明的位宽例化——价目表就是照这个宽度量的。
        # 撑到片上的 32 位会多出一截地址比较，账就对不上了。
        ic = (p.ip.get("contract") or {}).get("ctrl") or {}
        iaw, idw = ic.get("aw", 8), ic.get("dw", 32)
        shape = ic.get("shape", "flat")
        if idw != dw:
            raise Bad(f"{inst.name} 的数据宽 {idw} 与片上 {dw} 不一致，本版不做宽度转换")
        if shape != "none" and iaw > aw:
            raise Bad(f"{inst.name} 的地址宽 {iaw} 比片上 {aw} 还宽")
        decls.append(f"  {e['interface']}#({', '.join([str(iaw), str(idw)] + nums)}) "
                     f"{inst.name} <- {e['module']}({e['config_type']} {{ {args} }});")

        # 没有控制口的实例（核）不进地址图，只出现在发起方那一侧
        if shape != "none" and inst.ctrl:
            if inst.addr is None:
                raise Bad(f"{inst.name} 没有地址，且它的包没有 regmap.yaml 的 base")
            span = inst.size or (1 << iaw)
            inst_knobs = {k2: v2.value for k2, v2 in inst.values.items()}
            ip_irqs = [iq for iq in ((p.ip.get("contract") or {}).get("irq", []) or [])
                       if match_when(iq.get("when"), inst_knobs)]
            if len(ip_irqs) > 1 or any(iq.get("width") for iq in ip_irqs):
                multi_irq = True
            if not ip_irqs:
                one = "tagged Invalid"
                irqs.append("False")
            else:
                if ip_irqs[0].get("width"):
                    one = f"tagged Valid ({inst.name}.{ip_irqs[0]['name']} != 0)"
                else:
                    one = f"tagged Valid {inst.name}.{ip_irqs[0]['name']}"
                for iq in ip_irqs:
                    if w_irq := iq.get("width"):
                        w_val = int(inst.values[w_irq].value if w_irq in inst.values else w_irq)
                        for b_idx in range(w_val):
                            irqs.append(f"unpack({inst.name}.{iq['name']}[{b_idx}])")
                    else:
                        irqs.append(f"{inst.name}.{iq['name']}")
            cs = e.get("ctrl_slow")
            if slow_ctrl(e, inst.values):
                slows.append(f"  slowv[{ks}] = slowDevice({aw}'h{inst.addr:0{hexw}X}, "
                             f"{aw}'h{span:0{hexw}X}, "
                             f"narrowT({inst.name}.{cs}), {one});")
                ks += 1
            else:
                devs.append(f"  devs[{k}] = device({aw}'h{inst.addr:0{hexw}X}, "
                            f"{aw}'h{span:0{hexw}X}, "
                            f"narrow({inst.name}.{e.get('ctrl', 'regs')}), {one});")
                k += 1

        inst_knobs_pins = {k2: v2.value for k2, v2 in inst.values.items()}
        for s in e.get("pins") or []:
            if not match_when(s.get("when"), inst_knobs_pins):
                continue
            if s["type"] == MANAGER:
                if (inst.name, s["name"]) not in piped:
                    mgrs.append(f"{inst.name}.{s['name']}")
                continue
            if s["type"] == TARGET:
                # 会停顿的目标由 pipe 接，不往顶层透传
                continue
            inst_pins[(inst.name, s["name"])] = (
                f"{s['type']}{sub_targs(s, inst.values, p.name)}",
                f"{inst.name}.{s['name']}",
            )

    # 步 3：物理引脚处置（有 exports 段时强制四路闭合，无 exports 段时沿用自动透传以保兼容）
    raw_exp = root.ip.get("exports")
    if raw_exp is not None:
        exp_items = raw_exp if isinstance(raw_exp, list) else (raw_exp.get("pins") or [])
        tie_map = (raw_exp.get("tie") or {}) if isinstance(raw_exp, dict) else {}
        ties = set(tie_map.keys())
        unused = set(raw_exp.get("unused") or []) if isinstance(raw_exp, dict) else set()
        exported: set[tuple[str, str]] = set()
        for item in exp_items:
            if isinstance(item, str):
                ref, alias, cond = item, None, None
            else:
                ref, alias, cond = item["from"], item.get("as"), item.get("when")
            if cond is not None and not match_when(cond, when_ctx):
                continue
            if "." not in ref:
                raise Bad(f"XR-WIRE-002 {root.name}: exports 引用 {ref!r} 需写成 实例.端点")
            iname, pname = ref.split(".", 1)
            if (iname, pname) not in inst_pins:
                if iname in {i.name for i in res.instances}:
                    raise Bad(f"XR-WIRE-002 {root.name}: exports 指向不存在的引脚 {ref}")
                continue
            if (iname, pname) in wired:
                raise Bad(f"XR-WIRE-002 {root.name}: 引脚 {ref} 已在片内连线，不可同时导出")
            exported.add((iname, pname))
            if_type, expr = inst_pins[(iname, pname)]
            nm = alias or f"{iname}_{pname}"
            pins_if.append(f"  interface {if_type} {nm};")
            pins_impl.append(f"  interface {nm} = {expr};")

        for (iname, pname) in inst_pins:
            ref = f"{iname}.{pname}"
            if (iname, pname) in wired or (iname, pname) in exported:
                continue
            if ref in ties or ref in unused:
                continue
            raise Bad(f"XR-WIRE-002 {root.name}: 引脚 {ref} 未处置（需在 connect/exports/tie/unused 四选一）")
    else:
        unwired = sorted(f"{iname}.{pname}" for (iname, pname) in inst_pins if (iname, pname) not in wired)
        if unwired:
            raise Bad(f"XR-WIRE-002 {root.name}: 有未连线的物理引脚 {unwired}，必须显式声明 exports（或 tie/unused）")

    pure_stream = (k + ks == 0) and res.bus == "none" and bool((root.ip.get("pipe") or []) or (root.ip.get("connect") or []))
    if not (k + ks) and not pure_stream:
        raise Bad(f"{res.top} 的地址图是空的——至少要有一个带控制口的实例")

    # 片内连线。工具不认得信号的含义，只认「哪个实例的哪个方法」，路由写在
    # 装配清单的 connect 段里，这里只查名字、落成一条规则。名字认不出来就报错。
    wires = []
    if raw_exp is not None and isinstance(raw_exp, dict):
        for tidx, (tref, tval) in enumerate((raw_exp.get("tie") or {}).items()):
            wires += [f"  rule tie_{tidx};", f"    {tref}({_lit(tval) if isinstance(tval, bool) else tval});", "  endrule", ""]
    names = {i.name for i in _flatten_leaf_instances(res.instances)} | {i.name for i in res.instances}
    all_decl_names = {s.get("name") for s in root.ip.get("instances") or []}
    # 发起口接会停顿的目标：四个方法的握手，是 mkPipe 一个模块的事，
    # 不是一条方法调用，所以跟 connect 分开写。
    for n3, c in enumerate(root.ip.get("pipe") or []):
        unknown = set(c) - {"manager", "target", "kind", "cdc", "skid", "fifo", "timeout", "as_target", "desc"}
        if unknown:
            raise Bad(f"pipe 第 {n3 + 1} 条有不认识的键 {sorted(unknown)}")
        for k2 in ("manager", "target"):
            if not c.get(k2):
                raise Bad(f"pipe 第 {n3 + 1} 条没写 {k2}")
            who2 = str(c[k2]).split(".")[0]
            if who2 not in names:
                raise Bad(f"pipe 的 {k2} 指向不存在的实例 {who2}")
        if c.get("desc"):
            wires.append(f"  // {c['desc']}")
        pkind = c.get("kind", "reg")
        if pkind == "stream":
            if c.get("cdc"):
                wires.append(f"  Empty pipe{n3} <- mkStreamCdc({c['manager']}, {c['target']});")
            elif c.get("skid"):
                wires.append(f"  Empty pipe{n3} <- mkStreamSkidConnect({c['manager']}, {c['target']});")
            else:
                wires.append(f"  Empty pipe{n3} <- mkStreamConnect({c['manager']}, {c['target']});")
        elif pkind == "mem":
            wires.append(f"  Empty pipe{n3} <- mkMemPipe({c['manager']}, {c['target']});")
        else:
            tgt_expr = f"asTarget({c['target']})" if c.get("as_target") else c["target"]
            if c.get("timeout"):
                tgt_expr = f"mkRegTimeout({int(c['timeout'])}, {tgt_expr})"
            if c.get("cdc"):
                wires.append(f"  Empty pipe{n3} <- mkRegCdc({c['manager']}, {tgt_expr});")
            else:
                wires.append(f"  Empty pipe{n3} <- mkPipe({c['manager']}, {tgt_expr});")
        wires.append("")
    for n2, c in enumerate(root.ip.get("connect") or []):
        unknown = set(c) - {"from", "to", "args", "when", "desc"}
        if unknown:
            raise Bad(f"connect 第 {n2 + 1} 条有不认识的键 {sorted(unknown)}")
        if (w_cond := c.get("when")) is not None and not match_when(w_cond, when_ctx):
            continue
        tgt = str(c.get("to") or "")
        if not tgt:
            raise Bad(f"connect 第 {n2 + 1} 条没写 to")
        who = tgt.split(".")[0]
        if who not in names:
            if who in all_decl_names:
                continue
            raise Bad(f"connect 的 to 指向不存在的实例 {who}")
        if "from" in c:
            src = str(c["from"])
            src_who = src.split(".")[0]
            if src_who not in names:
                if src_who in all_decl_names:
                    continue
                raise Bad(f"connect 的 from 指向不存在的实例 {src_who}")
            args_list = [src]
        else:
            args_list = list(c.get("args") or [])
            for a in args_list:
                s2 = str(a)
                if is_v03 and _raw_expr(s2):
                    raise Bad(f"XR-SPEC-001 connect 第 {n2 + 1} 条在 spec 0.3 下不允许裸 BSV 表达式 {s2!r}")
                if "." not in s2 and "[" not in s2:
                    continue
                ref = s2.split(".")[0].split("[")[0].strip()
                if ref not in names:
                    if ref in all_decl_names:
                        continue
                    raise Bad(f"connect 的 args 提到不存在的实例 {ref}")
        call = ", ".join(str(a) for a in args_list)
        if c.get("desc"):
            wires.append(f"  // {c['desc']}")
        wires += [f"  rule wire{n2}_{who};",
                  f"    {tgt}({call});",
                  "  endrule", ""]
    if root.ip.get("irq_ctrl") and irqs:
        ic_tgt = root.ip["irq_ctrl"] if isinstance(root.ip["irq_ctrl"], str) else root.ip["irq_ctrl"].get("to")
        if ic_tgt:
            wires += ["  rule wire_irq_ctrl;", f"    {ic_tgt}(pack(irqv));", "  endrule", ""]

    ni = len(irqs) if multi_irq else (k + ks)
    if pure_stream:
        ni = 0
    if ni > 0:
        irq_if.append(f"  (* always_ready, result = \"irqs\" *) method Bit#({ni}) irqs;")
        if ks or multi_irq or root.ip.get("irq_ctrl"):
            irq_decl.append(f"  Vector#({ni}, Bool) irqv = newVector;")
            irq_decl += [f"  irqv[{i}] = {x};" for i, x in enumerate(irqs)]
            irq_impl.append(f"  method Bit#({ni}) irqs = pack(irqv);")
        else:
            irq_impl.append(f"  method Bit#({ni}) irqs = pack(irqsOf(devs));")

    if pure_stream:
        fabric = ["  // pure-stream coreless assembly (no register fabric)"]
        m = 0
    else:
        mkfab = (f"  RegTarget#({aw}, {dw}) fab <- mkFabricT(devs, slowv);" if ks
                 else f"  RegIf#({aw}, {dw}) fab <- mkFabric(devs);")
        adp_imports: list[str] = []
        if seg_plan.links:
            adp_imports, adp_decls = emit_adapter_bsv(seg_plan.links, aw, dw)
            seg_lines = ["  // segments: " + ", ".join(sorted(seg_plan.segments))]
            for lidx, lnk in enumerate(seg_plan.links):
                seg_lines.append(
                    f"  // link[{lidx}]: {lnk['from']} -> {lnk['to']} "
                    f"(kind={lnk['kind']}, cdc={lnk['cdc']}, bridge={lnk['bridge']}, width={lnk['width']})"
                )
            seg_lines.extend(adp_decls)
            mkfab += "\n" + "\n".join(seg_lines)
        m = len(mgrs)
        if not m and not ext and not neutral_bus:
            raise Bad(f"{res.top} 写了 bus: none，片上却没有发起方——地址图上的设备谁也访问不到")
        extmgr = []
        if ext:
            mgr_t = bus.get("manager_type") or "Apb4Manager"
            mgr_mk = bus.get("manager") or "mkApb4Manager"
            extmgr = [f"  {mgr_t}#({aw}, {dw}) extbus <- {mgr_mk};"]
        if m and ext:
            mgrs.append("extbus.mgr")
            m += 1
    if m and ks:
        # 会停顿的织体：仲裁住在 xbar/xrabi 的 mkArb 里，不在这里铺开。
        # 生成的顶层里不该有四十行自有 RTL——那既没人测，也违背「零自有 RTL」。
        fabric = [mkfab, *extmgr,
                  f"  Vector#({m}, RegManager#({aw}, {dw})) mgrs = newVector;"]
        fabric += [f"  mgrs[{i2}] = {g};" for i2, g in enumerate(mgrs)]
        fabric += ["  Empty arb <- mkArb(mgrs, fab);"]
    elif m:
        # 不造仲裁器：外部总线的绑定器与仲裁规则都调 fab.access，而一个动作方法
        # 一拍只能被调一次——**调度器**天然保证了互斥，外部口优先、片内发起方
        # 捡它不用的拍。片内之间的公平由 turn 轮转，固定优先级会让 DMA 一忙
        # 起来核就饿死，那是仿真里偶尔看得见、流片后天天看得见的毛病。
        #
        # 但仲裁与驱动必须**分成两条规则**：ready 与 resp 是 always_enabled 的
        # 输入，每拍都得给；而仲裁那条会被总线方法挡住，挡住的拍就给不出。
        # 中间用线传，没轮到就是 ready 为假。
        # 外部总线不再走零等待的绑定器：它在方法里直接调 access，而那个方法
        # 是 always_enabled 的，会把仲裁规则永久挡住。改用会等待的那个，
        # 外部口于是变成第 m 个发起方，与片内的一视同仁。
        fabric = [mkfab, *extmgr,
                  f"  Reg#(Bit#(TLog#(TAdd#({m}, 1)))) turn <- mkReg(0);",
                  f"  Vector#({m}, Wire#(Bool)) gnt <- replicateM(mkDWire(False));",
                  f"  Vector#({m}, Wire#(RegRsp#({dw}))) mrsp <- replicateM(",
                  "      mkDWire(RegRsp { rdata: 0, err: False }));",
                  "",
                  "  rule arbitrate;",
                  f"    Vector#({m}, Bool) v = newVector;",
                  f"    Vector#({m}, RegReq#({aw}, {dw})) q = newVector;"]
        for i2, g in enumerate(mgrs):
            fabric += [f"    v[{i2}] = {g}.valid;", f"    q[{i2}] = {g}.req;"]
        fabric += [
            f"    Bit#(TLog#(TAdd#({m}, 1))) s = 0;",
            "    Bool any = False;",
            "    // 轮转要在更宽的类型里算：turn + i 最大 2*(m-1)，在索引",
            "    // 自己的位宽里会回绕，回绕之后 `w >= m` 那句就救不回来，",
            "    // 某个发起方于是一次也轮不到——而 turn 只在授予时前进，",
            "    // 结果是它举着手、仲裁每拍判空闲，谁也不动。",
            f"    for (Integer i = 0; i < {m}; i = i + 1) begin",
            "      Bit#(8) w8 = zeroExtend(turn) + fromInteger(i);",
            f"      if (w8 >= {m}) w8 = w8 - {m};",
            f"      Bit#(TLog#(TAdd#({m}, 1))) w = truncate(w8);",
            "      if (!any && v[w]) begin s = w; any = True; end",
            "    end",
            "    if (any) begin",
            "      let y <- fab.access(q[s]);",
            f"      for (Integer i = 0; i < {m}; i = i + 1)",
            "        if (s == fromInteger(i)) begin",
            "          gnt[i] <= True;",
            "          mrsp[i] <= y;",
            "        end",
            f"      turn <= (s + 1 >= {m}) ? 0 : s + 1;",
            "    end",
            "  endrule",
            "",
            "  rule drive_managers;"]
        for i2, g in enumerate(mgrs):
            fabric += [f"    {g}.ready(gnt[{i2}]);",
                       f"    {g}.resp(gnt[{i2}], mrsp[{i2}]);"]
        fabric.append("  endrule")
    elif pure_stream:
        pass
    elif neutral_bus:
        fabric = [mkfab]
    else:
        # 片上只有这一个发起方，慢织体可以直接接到 PREADY 上，不必再排一次队
        b2 = bus["bindt"] if ks else bus["bind"]
        pins_t = bus_pins_type(bus["pins"], aw, dw, res.bus)
        fabric = [mkfab,
                  f"  {pins_t} sl <- {b2}(fab);"]

    ext_pins_t = bus_pins_type(bus["pins"], aw, dw, res.bus) if ext else ""
    neutral_if = [f"  interface {'RegTarget' if ks else 'RegIf'}#({aw}, {dw}) regs;"] if neutral_bus and not pure_stream else []
    neutral_impl = ["  interface regs = fab;"] if neutral_bus and not pure_stream else []
    dev_decls = [] if pure_stream else [
        f"  Vector#({k}, Device#({aw}, {dw})) devs = newVector;",
        *devs,
        *([f"  Vector#({ks}, SlowDevice#({aw}, {dw})) slowv = newVector;"] + slows if ks else []),
    ]
    L = [
        f"package {top_module}Pkg;",
        "",
        "// 由 ip.yaml 的 instances 段生成，勿手改。这个包里没有一行自有 RTL。",
        "",
        "import Vector::*;",
        "import RegIf::*;",
        "import Fabric::*;",
        *(["import Waist::*;"] if ks or any(c.get("cdc") or c.get("timeout") or c.get("as_target") for c in (root.ip.get("pipe") or [])) or seg_plan.links else []),
        *(["import Stream::*;"] if any(c.get("kind") == "stream" for c in (root.ip.get("pipe") or [])) else []),
        *(["import MemIf::*;"] if any(c.get("kind") == "mem" for c in (root.ip.get("pipe") or [])) else []),
        *([f"import {bus['pkg']}::*;"] if ext else []),
        *imports,
        *(adp_imports if not pure_stream and seg_plan.links else []),
        "",
        f"interface {top_module}Ifc;",
        *([f"  interface {ext_pins_t} bus;"] if ext else []),
        *neutral_if,
        *pins_if,
        *irq_if,
        "endinterface",
        "",
        "(* synthesize *)",
        '(* default_clock_osc = "clk", default_reset = "rst_n" *)',
        f"module mk{top_module}({top_module}Ifc);",
        "",
        *decls,
        "",
        *dev_decls,
        "",
        *fabric,
        "",
        *irq_decl,
        *([""] if irq_decl else []),
        # 规则要在方法与子接口之前：BSV 规定它们必须在块末（P0032）
        *wires,
        *([f"  interface bus = {'extbus.pins' if mgrs else 'sl'};"] if ext else []),
        *neutral_impl,
        *pins_impl,
        *irq_impl,
        "endmodule",
        "",
        "endpackage",
    ]
    if extra_fabric:
        extra_bsv.update(extra_fabric)
    if fabric_note:
        L.insert(3, f"// {fabric_note}")

    return "\n".join(L) + "\n", extra_bsv, foreign_rtl


def addr_map(res: Resolved) -> str:
    L = ["| 实例 | 包 | 基地址 | 大小 |", "|:--|:--|--:|--:|"]
    for _, i in res.walk():
        a = f"{i.addr:#010x}" if i.addr is not None else "-"
        s = f"{i.size:#x}" if i.size is not None else "-"
        L.append(f"| `{i.name}` | `{i.of}` | {a} | {s} |")
    return "\n".join(L)
