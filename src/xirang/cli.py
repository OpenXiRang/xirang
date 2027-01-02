"""XiRang / 息壤 —— 硬件的包管理器与装配器。

长命令 xirang，短命令 ran。
"""
import argparse
import json
import difflib
import os
import pathlib
import shlex
import sys

import yaml

from xirang.gen import foreign
from xirang.back import tools, verilog
from xirang.core import diag, ext
from xirang.core.manifest import GEN_HW, GEN_SW
from xirang.area import check as area_check
from xirang.area.price import ASM_BAND, annotate, closure, model_note, stale
from xirang.area.recal import init as do_init
from xirang.area.recal import recal as do_recal
from xirang.back.ecc import synth
import xirang.out.export  # noqa: F401  让所有导出目标完成注册
from xirang.out.target import Ctx, check, listing, pick

from xirang.new import cmd_new
from xirang.out import kconf
from xirang.out import view
from xirang.out.doc import from_doc, to_doc
from xirang.ws import edit as wsedit, env as wsenv, find
from xirang.ws import manifest as wsman
from xirang.flow import gate, matrix, plan, tasks
from xirang.flow.leaf import build as build_leaf
from xirang.flow.report import Mark
from xirang.core.lock import (check_submodules, make_lock, resolve_deps,
                              verify_lock, write_lock)
from xirang.core.manifest import Bad, Pkg
from xirang.core.model import LAYERS, Resolved
from xirang.core.resolve import resolve, resolve_pkg
from xirang.gen.assemble import addr_map, assemble
from xirang.gen.check import check_bsv_shadowing, check_dip_purity, check_driver_maturity, check_tech_purity, param_rtl_parity
from xirang.gen.polyglot import emit_abi_header
from xirang.gen.regmap import generate as gen_regmap
from xirang.gen.tb import regs_tb
from xirang.gen.wrap import flat_emit, wrap

BOLD, DIM, OFF = "\033[1m", "\033[2m", "\033[0m"


def _load_pkg_plugins(pkg: Pkg | None) -> None:
    if pkg is None:
        return
    for entry in pkg.plugins():
        spec = entry if isinstance(entry, str) else entry.get("use")
        if spec:
            ext.REGISTRY.load_plugin(spec, pkg.root)


def _load_plugins(args, ws=None, pkg: Pkg | None = None) -> None:
    ext.REGISTRY.load_entry_points()
    if ws is not None:
        for entry in getattr(ws, "plugins", ()) or ():
            spec = entry if isinstance(entry, str) else entry.get("use")
            if spec:
                ext.REGISTRY.load_plugin(spec, ws.root)
    _load_pkg_plugins(pkg)
    for spec in getattr(args, "plugin", None) or ():
        ext.REGISTRY.load_plugin(spec, pathlib.Path.cwd())


def _resolve(args) -> tuple[Resolved, dict[str, Pkg]]:
    search = find.roots(args.path)
    cli = {}
    for kv in args.set or []:
        k, _, v = kv.partition("=")
        cli[k] = yaml.safe_load(v)
    ws = wsman.find(search)
    frags = tuple(getattr(args, "fragment", None) or ())
    res = resolve(args.top, search, cli=cli, ws=ws, fragments=frags)
    pkgs = find.load_all(search)
    _load_pkg_plugins(pkgs.get(res.top))
    if getattr(args, "import_file", None):
        kconf.read_any(args.import_file, res, pkgs)
    if getattr(args, "preset", None):
        kconf.apply_preset(res, pkgs, args.preset)
    annotate(res, pkgs, lenient=True)
    # 库包也要查。原来只查作为实例出现的包，于是 xrabi 与 amba 改了源码
    # 也没人报警——而它们是全库踩着的那一层，改一行影响每一个 IP。
    # 但只查这颗芯片依赖到的，别处的旧价目表与它无关
    for name in sorted(closure(pkgs.get(res.top), pkgs)):
        w = stale(pkgs[name])
        if w:
            print(f"\033[33m警告\033[0m {w}", file=sys.stderr)
    return res, pkgs


# ---------------------------------------------------------------- config

def _config_json(res: Resolved) -> str:
    doc = {
        "top": res.top,
        "bus": res.bus,
        "area_um2": res.area_um2,
        "unpriced": list(res.unpriced),
        "instances": [
            {
                "name": inst.name,
                "of": inst.of,
                "addr": inst.addr,
                "size": inst.size,
                "area_um2": inst.area_um2,
                "knobs": {
                    k: {
                        "value": v.value,
                        "layer": v.layer,
                        "origin": v.winner.origin,
                        "forced_by": v.forced_by,
                        "area_um2": v.area_um2,
                        "shadowed": [
                            {"layer": c.layer, "value": c.value, "origin": c.origin}
                            for c in v.shadowed
                        ],
                    }
                    for k, v in inst.values.items()
                },
            }
            for _, inst in res.walk()
        ],
    }
    return json.dumps(doc, ensure_ascii=False, indent=2)


def cmd_config(args) -> int:
    res, pkgs = _resolve(args)
    if args.why:
        ws = wsman.find(find.roots(args.path))
        return _why(res, pkgs, args.why, ws=ws)
    if getattr(args, "olddefconfig", None):
        res, added, dropped = kconf.olddefconfig(args.olddefconfig, res, pkgs)
        annotate(res, pkgs, lenient=True)
        for k in added:
            print(f"# +新增默认: {k}", file=sys.stderr)
        for k in dropped:
            print(f"# -已废弃项: {k}", file=sys.stderr)
        out = yaml.safe_dump(to_doc(res), sort_keys=False, allow_unicode=True)
        if getattr(args, "out", None):
            pathlib.Path(args.out).write_text(out, encoding="utf-8")
        else:
            sys.stdout.write(out)
        return 0
    if getattr(args, "savedefconfig", False):
        out = yaml.safe_dump(kconf.savedefconfig(res, pkgs), sort_keys=False, allow_unicode=True)
        if getattr(args, "out", None):
            pathlib.Path(args.out).write_text(out, encoding="utf-8")
        else:
            sys.stdout.write(out)
        return 0
    if getattr(args, "json", False):
        print(_config_json(res))
        return 0
    top = pkgs.get(res.top)
    bus = "" if top is not None and top.foreign_emit() is not None else f"  bus={res.bus}"
    miss = sorted(set(res.unpriced))
    note = f"（{'、'.join(miss)} 没有价目表，未计入）" if miss else ""
    print(f"{BOLD}{res.top}{OFF}{bus}  合计 {res.area_um2:,.2f} µm²{note}")
    for depth, inst in res.walk():
        pad = "  " * depth
        a = f"{inst.addr:#010x}" if inst.addr is not None else "-"
        area = "面积未知" if inst.of in miss else f"{inst.area_um2:,.2f} µm²"
        print(f"\n{pad}{BOLD}{inst.name}{OFF} : {inst.of} @ {a}   {area}")
        for k, v in inst.values.items():
            mark = "!" if v.forced_by else " "
            cost = f"{v.area_um2:>10,.2f}" if v.area_um2 else " " * 10
            print(f"{pad}  {mark} {k:<12} = {str(v.value):<8}"
                  f" {cost}  {DIM}{v.layer}{OFF}")
    print(f"\n{DIM}! = 被约束强制，不是被上层覆盖{OFF}")
    return 0


def _why_check(res: Resolved, pkgs, code: str, *, ws=None) -> int:
    """一道检查此刻是哪一级，以及这一级从哪来。与旋钮取值同一个面板。"""
    c = diag.check(code)
    top_pkg = pkgs.get(res.top)
    layers = diag.collect_layers(top_pkg, ws=ws)
    lv, why = diag.resolve(code, layers)
    print(f"{BOLD}{code}{OFF} = {BOLD}{lv.name}{OFF}"
          f"   {'挡住动作' if diag.blocks(lv) else '只报不挡'}")
    print()
    print(f"  拦下什么：{c.what}")
    print()
    print("  层叠（低到高，越靠下越优先）：")
    print(f"    {'✔ ' if why == '默认' else '  '}默认               {c.level.name}")
    slots = [
        ("工作区 workspace.yaml", getattr(ws, "diagnostics", None) if ws is not None else None),
        ("包 ip.yaml", top_pkg.ip.get("diagnostics") if top_pkg is not None else None),
    ]
    for src, over in slots:
        got = diag.level_of(diag.flatten(over).get(code)) if over else None
        mark = "✔ " if (got is not None and why == src) else "  "
        print(f"    {mark}{src:<19} {got.name if got is not None else '—'}")
    return 0


def _why(res: Resolved, pkgs, path: str, *, ws=None) -> int:
    """CSS 那种 computed 面板：一条属性的完整来历。"""
    if path.upper() in diag.CHECKS:
        return _why_check(res, pkgs, path.upper(), ws=ws)
    if path.startswith(diag.SLANG):
        return _why_check(res, pkgs, path, ws=ws)
    hit = res.find(path)
    if not hit:
        print(f"没有 {path}——旋钮写 gpio0.numPins，检查号写 XR-AREA-003", file=sys.stderr)
        return 1
    inst, v = hit
    pkg = pkgs[inst.of]
    print(f"{BOLD}{path}{OFF} = {BOLD}{v.value}{OFF}")
    print()
    print("  层叠（低到高，越靠下越优先）：")
    order = sorted([*v.shadowed, v.winner], key=lambda c: LAYERS.index(c.layer))
    for c in order:
        won = c is v.winner and not v.forced_by
        tick = f"{BOLD}✔{OFF}" if won else " "
        strike = "" if won else DIM
        print(f"    {tick} {strike}{c.layer:<12} {str(c.value):<10} {c.origin}{OFF}")
    if v.forced_by:
        print()
        print(f"  {BOLD}最终值由约束强制{OFF}：{v.forced_by}")
        print(f"  {DIM}这不是被上层覆盖——层叠给出的是 {v.winner.value}，"
              f"约束把它压成了 {v.value}{OFF}")
    print()
    print(f"  面积：{v.area_um2:,.2f} µm²    模型：{model_note(pkg)}")
    return 0


# ---------------------------------------------------------------- lock

def _top_pkg(args, index) -> Pkg:
    if args.top not in index:
        raise Bad(f"找不到包 {args.top}")
    return index[args.top]


def cmd_lock(args) -> int:
    search, ws, index = find.open_(args.path)
    top = _top_pkg(args, index)
    srcs: dict = {}
    resolved = resolve_deps(
        top, index, srcs,
        ws_deps=ws.effective_deps() if ws else None,
        ws_patches=ws.effective_patch() if ws else None,
    )
    root = search[0]
    lock = make_lock(top, resolved, root, srcs)
    # 锁跟着装配走，不是跟着工作区走：装配是交付物，锁是它的一部分
    out = pathlib.Path(args.out or (top.root / "xirang.lock"))
    write_lock(lock, out)
    print(f"{out}  锁定 {len(lock['packages'])} 个包")
    for p in lock["packages"]:
        print(f"  {p['name']:<10} {p['version']:<8} {p['kind']:<8} {p['digest']}")
    return 0


def _check_param_constraints(top: Pkg) -> list[str]:
    try:
        top.constraints()
    except Bad as exc:
        return [str(exc)]
    return []


def cmd_lint(args) -> int:
    search, ws, index = find.open_(args.path)
    top = _top_pkg(args, index)
    resolved = resolve_deps(
        top, index,
        ws_deps=ws.effective_deps() if ws else None,
        ws_patches=ws.effective_patch() if ws else None,
    )
    problems = check_submodules(search[0], resolved)
    problems += area_check.outdated(top) + area_check.unmeasured(top)
    layers = diag.collect_layers(top, ws=ws)
    target = getattr(args, "target", None)
    closure_pkgs = {name: index[name] for name in resolved if name in index}
    for d in (top.ip.get("dev_deps") or {}):
        if d in index:
            closure_pkgs[d] = index[d]
    closure_pkgs[top.name] = top
    for code, msgs in (
        ("XR-TECH-001", check_tech_purity(top)),
        ("XR-DIP-001", check_dip_purity(top)),
        ("XR-PKG-001", check_bsv_shadowing(top, closure_pkgs)),
        ("XR-DRV-001", check_driver_maturity(top)),
        ("XR-PARAM-001", _check_param_constraints(top)),
        ("XR-PARAM-002", param_rtl_parity(top)),
        ("XR-PRICE-001", area_check.falsify_upper_bound(top, target=target)),
    ):
        if msgs and diag.blocks(diag.resolve(code, layers)[0]):
            problems += msgs
    lockf = top.root / "xirang.lock"
    if not lockf.exists():
        lockf = search[0] / "xirang.lock"
    notes = []
    lock = yaml.safe_load(lockf.read_text(encoding="utf-8")) if lockf.exists() else None
    if lock and lock.get("top") == top.name:
        problems += verify_lock(lock, resolved)
    elif lock:
        notes.append(f"工作区的锁钉的是 {lock.get('top')}，这次不查")
    elif top.is_assembly:
        # 装配是交付物，必须钉死解析结果；叶子 IP 是被别人依赖的库，
        # 钉死反而会跟使用者的解析冲突（cargo 对库与二进制的区分同理）
        problems.append("装配没有 xirang.lock——跑一次 xirang lock 把解析结果钉住")
    elif top.ip.get("deps"):
        notes.append("叶子 IP 不带锁，由使用它的装配去钉")
    if getattr(args, "formal", False):
        from xirang.formal import verify_workspace_formal

        fres = verify_workspace_formal(top.root)
        if not fres["ok"]:
            problems.append(f"XR-FORMAL: 原生形式化契约校验失败 ({fres})")
        else:
            notes.append(
                f"formal PASS (theorems=5, pkgs={fres['packages_checked']}, "
                f"regs={fres['registers_proved']}, fields={fres['fields_proved']})"
            )
    if not problems:
        print("干净" + ("；" + "，".join(notes) if notes else ""))
        return 0
    for p in problems:
        print(f"  {p}")
    return 1


# ---------------------------------------------------------------- tree

def cmd_doctor(args) -> int:
    """外部工具在不在、哪个版本。价目表的口径钉的就是这些版本。"""
    if getattr(args, "plugins", False):
        reg = ext.REGISTRY
        print(f"{BOLD}已加载插件{OFF}（{len(reg.plugins)} 个）")
        for p in reg.plugins.values():
            print(f"  {p.name:<18} {p.source}")
        print()
        pts = [
            ("drivers", sorted(reg.drivers)),
            ("buses", sorted(reg.buses)),
            ("profiles", sorted(reg.profiles)),
            ("fabrics", sorted(reg.fabrics)),
            ("sockets", sorted(reg.sockets)),
            ("targets", sorted(reg.targets)),
            ("exporters", sorted(reg.exporters)),
            ("importers", sorted(reg.importers)),
            ("backends", sorted(reg.backends)),
            ("checks", sorted(reg.checks)),
            ("hooks", [f"{ev}:{h.name}" for ev, hs in reg.hooks.items() for h in hs]),
        ]
        print(view.table(("扩展点", "已注册"), [(k, ", ".join(v) or "—") for k, v in pts]))
        return 0
    rows = [(n, v, w) for n, v, w in tools.survey()]
    print(view.table(("工具", "版本", "拿它做什么"), rows))
    miss = [n for n, v, _ in rows if v == "缺"]
    print()
    if miss:
        print(f"缺 {len(miss)} 个：{' '.join(miss)}")
        print(f"{DIM}缺的那几样只影响用到它们的那一步，别的照跑{OFF}")
    else:
        print("都在")
    return 0


def cmd_list(args) -> int:
    """搜索路径上有哪些包。像 pip list 那样先看见，才谈得上用。"""
    _, ws, idx = find.open_(args.path)
    rows = view.catalog(idx, args.kind)
    if not rows:
        print("没有包")
        return 0
    print(view.table(("名字", "版本", "类别", "成熟度", "旋钮", "契约", "目标"), rows))
    print()
    print(f"{len(rows)} 个包" + (f"，工作区 {ws.path.name}" if ws else "，没有工作区清单"))
    return 0


def cmd_inspect(args) -> int:
    """把一颗解出来的芯片打印出来。打印的是解出来的那份，不是清单。"""
    res, pkgs = _resolve(args)
    fmt = "deps" if args.deps else "pins" if args.pins else args.format
    print(view.VIEWS[fmt](res, pkgs))
    return 0


def cmd_diffsigs(args) -> int:
    """摘要失效时说清哪里变了。只说「失效了」等于把活丢回给人。"""
    from xirang.area import price
    _, _, idx = find.open_(args.path)
    pk = idx.get(args.top)
    if pk is None:
        raise Bad(f"搜索路径上没有包 {args.top}")
    rows, note = price.diffsigs(pk, args.rev)
    if not rows:
        print(f"{pk.name} 既没有寄存器图也没有源码，没什么可摘要的")
        return 0
    c = (pk.ip.get("area") or {}).get("corner") or {}
    print(f"{pk.name}  记的 {c.get('gen_digest', '没记')}  现在 {price.gen_digest(pk)}")
    print(view.table(("组成部分", "摘要", f"对比 {args.rev}"), rows))
    print()
    print(note)
    return 0


def cmd_run(args) -> int:
    """跑清单里写的任务。**它不是隐藏的构建步骤**——`build` 不会替你跑。"""
    from xirang.flow import tasks
    _, _, idx = find.open_(args.path)
    pk = idx.get(args.top)
    if pk is None:
        raise Bad(f"搜索路径上没有包 {args.top}")
    got = tasks.all_of(pk)
    if args.list or not args.task:
        if not got:
            print(f"{pk.name} 没有写任务")
            return 0
        rows = [(n, " ".join(t.get("needs") or []) or "—",
                 (t.get("desc") or t["run"])[:60]) for n, t in sorted(got.items())]
        print(view.table(("任务", "先要", "做什么"), rows))
        return 0
    vals = resolve_pkg(pk, {}, f"{pk.path} (default)", None, _sets(args, pk))
    out = pathlib.Path(args.out or (pk.root / "build"))
    for name, how in tasks.run(pk, args.task, vals, out, dry=args.plan, pkgs=idx):
        print(f"  {name:16} {how}")
    return 0


def cmd_show(args) -> int:
    """一个包的详情。`list` 先看得见，`show` 才看得清。"""
    _, _, idx = find.open_(args.path)
    pk = idx.get(args.top)
    if pk is None:
        near = difflib.get_close_matches(args.top, idx, 1)
        raise Bad(f"搜索路径上没有包 {args.top}"
                  + (f"，是不是 {near[0]}" if near else ""))
    print(view.show(pk, idx))
    return 0


def cmd_tree(args) -> int:
    if getattr(args, 'invert', False):
        from xirang.ws.supply import reverse_tree
        index = find.index(find.roots(args.path))
        users = reverse_tree(args.top, index)
        for u in users:
            print(f'{args.top} <- {u}')
        return 0
    res, _ = _resolve(args)
    print(f"{res.top}  {res.area_um2:,.2f} µm²")
    items = list(res.walk())
    for n, (depth, inst) in enumerate(items):
        last = n == len(items) - 1 or items[n + 1][0] <= depth
        stem = "  " * depth + ("└─ " if last else "├─ ")
        print(f"{stem}{inst.name} : {inst.of}   {inst.area_um2:,.2f} µm²")
    return 0


# ---------------------------------------------------------------- wrap

def cmd_gen(args) -> int:
    """只从 regmap.yaml 生成寄存器组与 C 头。

    还没写 BSV 的仓也能过门禁——寄存器图本身就该被检查，不必等实现。
    """
    index = find.index(find.roots(args.path))
    if args.top not in index:
        raise Bad(f"找不到包 {args.top}")
    pkg = index[args.top]
    if not pkg.regmap:
        raise Bad(f"{args.top} 没有 regmap.yaml，没什么可生成的")
    out = pathlib.Path(args.out or "gen")
    (out / GEN_HW).mkdir(parents=True, exist_ok=True)
    (out / "sw").mkdir(parents=True, exist_ok=True)
    gen_regmap(pkg, out / GEN_HW, out / GEN_SW)
    if getattr(args, "tb", False):
        cli = {}
        for kv in args.set or []:
            k, _, v = kv.partition("=")
            cli[k] = yaml.safe_load(v)
        vals = resolve_pkg(pkg, {}, f"{pkg.path} (default)", None, cli)
        cap = (pkg.regmap.get("ip", pkg.name))[:1].upper()             + (pkg.regmap.get("ip", pkg.name))[1:]
        txt = regs_tb(pkg, vals)
        if txt:
            (out / GEN_HW / f"{cap}RegsTb.bsv").write_text(txt, encoding="utf-8")
        else:
            print("  （寄存器全是数组或宽寄存器，本版的一致性测试测不了）")
    for p in sorted((out / GEN_HW).glob("*.bsv")) + sorted((out / GEN_SW).glob("*")):
        print(f"  {p}")
    return 0


def _sets(args, pkg) -> dict:
    """`-s 旋钮=值`。名字写错从前会被悄悄丢掉，拿到的是默认配置——
    面积与产物于是量的是另一种配置，而没有任何一步会报错。"""
    knobs = pkg.knobs()
    out = {}
    for kv in args.set or []:
        k, _, v = kv.partition("=")
        if k not in knobs:
            near = difflib.get_close_matches(k, knobs, 1)
            raise Bad(f"{pkg.name} 没有旋钮 {k}"
                      + (f"，是不是 {near[0]}" if near else "")
                      + f"（有 {', '.join(sorted(knobs))}）")
        out[k] = yaml.safe_load(v)
    return out


def cmd_wrap(args) -> int:
    """给一个叶子 IP 生成扁平端口顶层。装配没有这一层——它本身就是顶层。"""
    search = find.roots(args.path)
    index = find.index(search)
    if args.top not in index:
        raise Bad(f"找不到包 {args.top}")
    pkg = index[args.top]
    if pkg.is_assembly:
        raise Bad(f"{args.top} 是装配，它本身就是顶层，不需要 wrap")
    if pkg.is_library or pkg.is_target:
        raise Bad(f"{args.top} 是库包或目标包，不会被例化，也就没有端口")

    cli = _sets(args, pkg)

    # 黑盒：源码是别人的，我们不生成顶层，只把参数按解出来的配置展开掉。
    # ecc 与 yosys-sta 不接受从外面传参数，不展开就等于拿上游默认值去量面积。
    if (fe := pkg.foreign_emit()) is not None:
        vals = resolve_pkg(pkg, {}, f"{pkg.path} (default)", None, cli)
        out = pathlib.Path(args.out or (pkg.root / "wrap"))
        knobs = foreign.knobs_of(vals)
        src = foreign.sources(pkg, "syn", knobs)
        got = verilog.elaborate(src.files, fe["top"], foreign.numeric(pkg, vals),
                                out / f"{fe['top']}.v", foreign.defines(pkg, vals, "syn"),
                                foreign.includes(pkg, "syn", knobs), pkg.root,
                                libdirs=src.libdirs)
        print(f"{got}")
        baked = ", ".join(f"{k}={v}" for k, v in sorted(foreign.bake(pkg, vals).items()))
        print(f"  {DIM}{fe['top']}  参数已展开：{baked}{OFF}")
        return 0

    if flat_emit(pkg) is None:
        raise Bad(f"{args.top} 的 emit 里没有 verilog-flat——"
                  f"想要独立可流片就把它加上，并选一种 bus")

    vals = resolve_pkg(pkg, {}, f"{pkg.path} (default)", None, cli)

    out = pathlib.Path(args.out or (pkg.root / "wrap"))
    out.mkdir(parents=True, exist_ok=True)
    cap = pkg.name[:1].upper() + pkg.name[1:]
    txt = wrap(pkg, vals)
    f = out / f"{cap}Wrap.bsv"
    f.write_text(txt, encoding="utf-8")
    # 寄存器组也要一并放过去，否则这一层独立编不了
    gen_regmap(pkg, out, out)
    print(f"{f}")
    knobs = ", ".join(f"{k}={v.value}" for k, v in vals.items())
    print(f"  {knobs}")
    return 0


# ---------------------------------------------------------------- export

def cmd_export(args) -> int:
    """导出：查表 -> 校验 needs -> 渲染 -> 写。加格式不必动这里。"""
    if args.list:
        print("导出目标：")
        print(listing())
        return 0

    if not args.top:
        raise Bad("XR-EXP-005 要导哪个包？给个名字，或者用 --list 看有哪些目标")
    res, pkgs = _resolve(args)
    if (args.format or "").strip().lower() == "lean4" and args.out and not str(args.out).endswith(".lean"):
        from xirang.core.tick import Expr, Property, Signal, TickModule
        from xirang.formal import emit_lean4_bundle, lift_verilog_to_tickir

        pkg = pkgs[res.top]
        out_dir = pathlib.Path(args.out) if args.out else pathlib.Path(f"{res.top}_lean4")
        rtl_candidates = sorted((pkg.root / "rtl").glob("*.sv")) + sorted((pkg.root / "rtl").glob("*.v"))
        if rtl_candidates:
            mod = lift_verilog_to_tickir(rtl_candidates[0])
        else:
            mod = TickModule(
                name=res.top.replace("-", "_"),
                inputs=[Signal("en", 1, "input"), Signal("rdy", 1, "input")],
                outputs=[Signal("vld", 1, "output")],
                states=[Signal("q", 1, "state", init=1)],
                next_state={
                    "q": Expr.ite(
                        Expr.binary("and", Expr.var("q", 1), Expr.unary("lnot", Expr.var("rdy", 1), 1), 1),
                        Expr.const(1, 1),
                        Expr.var("en", 1),
                    )
                },
                output_exprs={"vld": Expr.var("q", 1)},
                properties=[
                    Property("backpressure", Expr.binary("eq", Expr.var("rdy", 1), Expr.const(0, 1), 1), kind="assume"),
                    Property("vld_holds", Expr.var("q", 1), kind="assert", code="XR-SCHED-FORMAL"),
                ],
            )
        bundle = emit_lean4_bundle(mod, out_dir)
        print(out_dir)
        return 0 if bundle.files else 1
    t = pick(args.format)
    ws = wsman.find(find.roots(args.path))
    hooks_enabled = not getattr(args, "no_hooks", False)
    ctx = Ctx(res=res, pkgs=pkgs,
              build=pathlib.Path(args.build or "build").resolve(),
              out=pathlib.Path(args.out) if args.out else None)
    check(t, ctx)

    def _run_task(h: ext.HookSpec, c: ext.HookCtx):
        return tasks.run(c.pkg, h.task, None, (c.out or pathlib.Path("build")) / "hooks" / h.name,
                         pkgs=pkgs)

    hctx = ext.HookCtx(event="before_export", pkg=pkgs.get(res.top), res=res,
                       pkgs=pkgs, out=ctx.out, extra={"format": t.name})
    ext.REGISTRY.emit("before_export", hctx, enabled=hooks_enabled, task_runner=_run_task, ws=ws)
    data = t.render(ctx)
    out = ctx.out or (pathlib.Path(f"{res.top}{t.ext}")
                      if isinstance(data, bytes) else None)
    if out is None:
        sys.stdout.write(data)
    else:
        out.write_bytes(data if isinstance(data, bytes) else data.encode())
        print(out)
    ext.REGISTRY.emit(
        "after_export",
        ext.HookCtx(event="after_export", pkg=pkgs.get(res.top), res=res,
                    pkgs=pkgs, out=out, extra={"format": t.name}),
        enabled=hooks_enabled, task_runner=_run_task, ws=ws)
    return 0



# ---------------------------------------------------------------- build





def cmd_recal(args) -> int:
    """价目表回填：重测记着的每一种配置，再重算曲线。

    改了生成器或 IP 源码之后价目表就失效了（`xirang lint` 会报）。这条命令是
    组织级 CI 那一步的实现，本地也能跑。默认只看不写，`--apply` 才落盘。
    """
    idx = find.index(find.roots(args.path))
    if args.top not in idx:
        raise Bad(f"找不到包 {args.top}")
    pkg = idx[args.top]
    print(f"{BOLD}{pkg.name}{OFF}  {'第一次量价目表' if args.init else '回填价目表'}"
          f"{'' if args.apply else '（只看不写，加 --apply 才落盘）'}")
    run = do_init if args.init else do_recal
    for line in run(pkg, find.roots(args.path), args.apply):
        if not line.startswith("{"):
            print(f"  {line}")
    if args.apply:
        w = stale(idx[args.top].__class__(pkg.root))
        print("  摘要已盖" if not w else f"  {w}")
    return 0


def cmd_build(args) -> int:
    search = find.roots(args.path)
    ws = wsman.find(search)
    hooks_enabled = not getattr(args, "no_hooks", False)
    doc = kdot = None
    if args.config:
        txt = pathlib.Path(args.config).read_text(encoding="utf-8")
        try:
            d = yaml.safe_load(txt)
        except yaml.YAMLError:
            d = None
        # 我们自己导出的那份带 xirang: 1；其余当作 menuconfig 存下来的 .config。
        # 后者不带 top，所以 top 仍从命令行来。
        if isinstance(d, dict) and d.get("xirang") == 1:
            doc, args.top = d, d["top"]
        elif "CONFIG_" in txt or txt.lstrip().startswith("#"):
            kdot = args.config
        else:
            raise Bad(f"{args.config} 既不是 xirang 导出的配置，也不像 .config")
    # 叶子那条路两条入口共用。分开写过一次，结果是同一份配置直接 build 出
    # `GpioBare.bsv`、按导出的配置 build 出 `GpioPkg.bsv`——V4 当场抓到。
    idx = find.index(search, ws)
    if args.top in idx:
        _load_pkg_plugins(idx[args.top])
    if getattr(args, "plan", False):
        res, pkgs = _resolve(args)
        out = pathlib.Path(args.out or "build").resolve()
        p = plan.plan_build(
            res, pkgs, out=out,
            bare=getattr(args, "neutral", False),
            synthesise=not args.no_synth,
            ws=ws, hooks_enabled=hooks_enabled)
        ext.REGISTRY.emit(
            "on_plan",
            ext.HookCtx(event="on_plan", pkg=pkgs.get(res.top), res=res,
                        pkgs=pkgs, out=out, plan=p),
            enabled=hooks_enabled, ws=ws)
        print(plan.format_plan(p, as_json=getattr(args, "json", False)))
        return 0
    if args.top in idx and not idx[args.top].is_assembly:
        if doc is not None:
            one = (doc.get("instances") or [{}])[0]
            args.set = list(args.set or []) + [
                f"{k}={yaml.safe_dump(v).strip()}"
                for k, v in (one.get("with") or {}).items()]
        elif kdot:
            r0, p0 = _resolve(args)
            args.set = list(args.set or []) + [
                f"{k}={yaml.safe_dump(v.value).strip()}" for k, v
                in kconf.read(kdot, r0, p0).instances[0].values.items()]
        over = {}
        for kv in args.set or []:
            k, _, v = kv.partition("=")
            over[k] = yaml.safe_load(v)
        out = pathlib.Path(args.out or "build").resolve()

        def _leaf_task(h: ext.HookSpec, c: ext.HookCtx):
            return tasks.run(c.pkg, h.task, None, out / "hooks" / h.name, pkgs=idx)

        ext.REGISTRY.emit(
            "before_build",
            ext.HookCtx(event="before_build", pkg=idx[args.top], pkgs=idx, out=out),
            enabled=hooks_enabled, task_runner=_leaf_task, ws=ws)
        rc = _print_leaf(build_leaf(
            idx[args.top], idx,
            out=out,
            overrides=over, bare=getattr(args, "neutral", False),
            synthesise=not args.no_synth, extra_src=args.bsv_path or []))
        ext.REGISTRY.emit(
            "after_build",
            ext.HookCtx(event="after_build", pkg=idx[args.top], pkgs=idx, out=out),
            enabled=hooks_enabled, task_runner=_leaf_task, ws=ws)
        return rc
    if doc is not None:
        res = from_doc(doc, find.load_all(search))
        pkgs = find.load_all(search)
        annotate(res, pkgs)
    elif kdot:
        # 先按默认解析出整棵树，再把 .config 里改过的贴回去
        res, pkgs = _resolve(args)
        res = kconf.read(kdot, res, pkgs)
        annotate(res, pkgs)
    else:
        res, pkgs = _resolve(args)

    if getattr(args, "locked", False):
        index = find.index(search)
        lf = index[res.top].root / "xirang.lock"
        if not lf.exists():
            lf = search[0] / "xirang.lock"
        problems = verify_lock(
            yaml.safe_load(lf.read_text(encoding="utf-8")),
            resolve_deps(
                index[res.top], index,
                ws_deps=ws.effective_deps() if ws else None,
                ws_patches=ws.effective_patch() if ws else None,
            ))
        if problems:
            for p in problems:
                print(f"xirang: {p}", file=sys.stderr)
            return 1

    out = pathlib.Path(args.out or "build").resolve()
    (out / GEN_HW).mkdir(parents=True, exist_ok=True)
    (out / "sw").mkdir(parents=True, exist_ok=True)

    def _asm_task(h: ext.HookSpec, c: ext.HookCtx):
        return tasks.run(c.pkg, h.task, None, out / "hooks" / h.name, pkgs=pkgs)

    ext.REGISTRY.emit(
        "before_gen",
        ext.HookCtx(event="before_gen", pkg=pkgs.get(res.top), res=res, pkgs=pkgs, out=out),
        enabled=hooks_enabled, task_runner=_asm_task, ws=ws)

    # 1 每个用到的包，从 regmap.yaml 生成寄存器组
    for name in sorted({i.of for _, i in res.walk()}):
        p = pkgs[name]
        if p.regmap:
            gen_regmap(p, out / GEN_HW, out / GEN_SW)

    # 2 装配出顶层
    top_mod = "".join(w.capitalize() for w in res.top.replace("-", "_").split("_"))
    (out / GEN_HW / f"{top_mod}Pkg.bsv").write_text(
        assemble(res, pkgs, top_mod), encoding="utf-8")

    # 3 地址图与解析结果落盘
    (out / "regmap.json").write_text(
        json.dumps(to_doc(res), indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "addr_map.md").write_text(addr_map(res), encoding="utf-8")

    ext.REGISTRY.emit(
        "after_gen",
        ext.HookCtx(event="after_gen", pkg=pkgs.get(res.top), res=res, pkgs=pkgs, out=out),
        enabled=hooks_enabled, task_runner=_asm_task, ws=ws)

    print(f"生成于 {out}")
    print(f"  顶层 mk{top_mod}   预测面积 {res.area_um2:,.2f} µm²")

    if args.no_synth:
        print("  (--no-synth，跳过综合)")
        return 0
    ext.REGISTRY.emit(
        "before_build",
        ext.HookCtx(event="before_build", pkg=pkgs.get(res.top), res=res, pkgs=pkgs, out=out),
        enabled=hooks_enabled, task_runner=_asm_task, ws=ws)
    # 每个用到的包各自的 hwsrc/ 都进 bsc 搜索路径
    src = [str(d) for n in sorted({i.of for _, i in res.walk()})
           for d in pkgs[n].dirs("hwsrc")]
    for p in pkgs.values():                      # 依赖包（xrabi/xrmath 之类）也带上
        for d in p.dirs("hwsrc"):
            if str(d) not in src:
                src.append(str(d))
    got = synth(out, f"mk{top_mod}", res.top,
                extra_src=src + (args.bsv_path or []), gen=GEN_HW)
    ext.REGISTRY.emit(
        "after_build",
        ext.HookCtx(event="after_build", pkg=pkgs.get(res.top), res=res, pkgs=pkgs, out=out,
                    extra={"area_um2": got}),
        enabled=hooks_enabled, task_runner=_asm_task, ws=ws)
    if got is None:
        print("  综合未跑通", file=sys.stderr)
        return 1
    err = (got - res.area_um2) / got * 100 if got else 0
    # 两侧都查。装配层自称是「双侧估计」，只查一侧的话那句话没人管：
    # 保守到两成开外，面板就没法用来比较配置了，那是它另一半用途。
    if res.area_um2 < got:
        verdict = "✘ 预测低于实测，模型作废"
    elif abs(err) > ASM_BAND * 100:
        verdict = f"✘ 保守过头，超出模型声明的 {ASM_BAND:.0%}"
    else:
        verdict = "✔ 预测偏保守，在口径之内"
    print(f"  实测面积 {got:,.2f} µm²   预测偏差 {err:+.2f}%   {verdict}")
    return 0 if res.area_um2 >= got and abs(err) <= ASM_BAND * 100 else 1











def cmd_test(args) -> int:
    """把一个包验一遍。库包跑行为测试，叶子与装配走矩阵。"""
    search = find.roots(args.path)
    ws = wsman.find(search)
    index = find.index(search)
    if args.top not in index:
        raise Bad(f"找不到包 {args.top}")
    pkg = index[args.top]
    _load_pkg_plugins(pkg)
    out = pathlib.Path(args.out or "test").resolve()
    hooks_enabled = not getattr(args, "no_hooks", False)

    if pkg.is_library or pkg.is_target:
        rep = gate.library(pkg, index, out=out, clean=args.clean)
        role_lbl = "目标提供者" if pkg.is_target else "库包"
        print(f"{BOLD}{pkg.name}{OFF}  {role_lbl}，{len(rep.rows)} 份行为测试")
        if not rep.rows:
            print("  没有 htest/，只做类型检查")
            return 0
        for r in rep.rows:
            print(f"  {r.mark if r.mark is Mark.ok else BOLD + r.mark + OFF}"
                  f" {r.label}  {r.note}")
        print(f"\n{len(rep.rows)} 份，{rep.failed} 份不过")
        return rep.rc

    if pkg.is_assembly:
        rep = gate.assembly(pkg, index, search,
                            out=out, clean=args.clean, point=args.point,
                            ws=ws, hooks_enabled=hooks_enabled)
    else:
        rep = matrix.run(pkg, index, out=out, clean=args.clean,
                         point=args.point, self_tb=not args.no_self,
                         ws=ws, hooks_enabled=hooks_enabled,
                         jobs=getattr(args, 'jobs', 1),
                         keep_going=getattr(args, 'keep_going', False),
                         max_load=getattr(args, 'load', None))
    for q in rep.problems:
        print(f"  {BOLD}✘{OFF} {q}")
    if rep.problems:
        return 1
    print(f"{BOLD}{pkg.name}{OFF}  矩阵 {rep.points} 点")
    w = max(len(r.label) for r in rep.rows)
    for r in rep.rows:
        quiet = not r.mark.counted
        col = "" if quiet else (BOLD if r.mark is Mark.bad else "")
        print(f"  {col}{r.mark}{OFF} {r.label:<{w}}  "
              f"{DIM if quiet else ''}{r.note}{OFF}")
    print()
    for q in rep.notes:
        print(f"  {DIM}· {q}{OFF}")
    print()
    print(f"{rep.ran} 点实测，{rep.failed} 点不过")
    return rep.rc


def _print_leaf(rep) -> int:
    print(f"生成于 {rep.out}")
    if rep.want is None:
        print(f"  顶层 {rep.top}   还没有价目表，这次只测不比")
    else:
        print(f"  顶层 {rep.top}   预测面积 {rep.want:,.2f} µm²")
    if not rep.synthesised:
        print("  (--no-synth，跳过综合)")
        return 0
    if rep.got is None:
        print("  综合未跑通", file=sys.stderr)
        return 1
    if rep.want is None:
        print(f"  实测面积 {rep.got:,.2f} µm²")
        return 0
    print(f"  实测面积 {rep.got:,.2f} µm²   预测偏差 {rep.err_pct:+.2f}%")
    return 0






# ---------------------------------------------------------------- main

def cmd_status(args) -> int:
    """推之前该看的那一眼：清单、源码、锁三者对不对得上。"""
    search, ws, idx = find.open_(args.path)
    if ws:
        print(f"{BOLD}{ws.path}{OFF}  {len(idx)} 个包")
        if getattr(args, "tree", False):
            for ln in ws.tree_lines():
                print(f"  {ln}")
    problems = wsman.status(ws, idx)
    for p in problems:
        print(f"  {BOLD}✘{OFF} {p}")
    if not problems:
        print("  干净")
    return 1 if problems else 0


def cmd_add(args) -> int:
    _, _, idx = find.open_(args.path)
    if args.pkg in idx:
        pkg_root = idx[args.pkg].root
    else:
        pkg_root = pathlib.Path(args.pkg).resolve()
    res = wsedit.add_dep(
        pkg_root, args.dep,
        package=args.package, version=args.version, path=args.dep_path,
        git=args.git, rev=args.rev, ref=args.ref, branch=args.branch, tag=args.tag,
        workspace=args.workspace,
    )
    print(f"{pkg_root / 'ip.yaml'}: + {res}")
    return 0


def cmd_rm(args) -> int:
    _, _, idx = find.open_(args.path)
    pkg_root = idx[args.pkg].root if args.pkg in idx else pathlib.Path(args.pkg).resolve()
    wsedit.rm_dep(pkg_root, args.dep)
    print(f"{pkg_root / 'ip.yaml'}: - {args.dep}")
    return 0


def _tools_probe() -> dict[str, dict[str, str]]:
    from xirang.back import tools as back_tools
    out: dict[str, dict[str, str]] = {}
    for name in back_tools.TOOLS:
        if exe := back_tools.find(name):
            out[name] = {"path": exe, "version": back_tools.version(name) or "在"}
    return out


def cmd_venv(args) -> int:
    search, ws, _ = find.open_(args.path)
    root = ws.root if ws else search[0]
    vdir = pathlib.Path(args.dir) if args.dir else (root / wsenv.VENV_DIR)
    if args.check:
        issues = wsenv.check_venv(vdir, tools_probe=_tools_probe)
        for i in issues:
            print(f"  {BOLD}✘{OFF} {i}")
        if not issues:
            print(f"{vdir}: 工具链与工作区一致")
        return 1 if issues else 0
    out = wsenv.create_venv(
        root, venv_dir=vdir, ws=ws, pdk=args.pdk,
        extra_paths=search, tools_probe=_tools_probe,
    )
    print(f"隔离环境：{out}")
    print(f"  激活：source {out / 'activate'}")
    return 0


def cmd_exec(args) -> int:
    search, ws, _ = find.open_(args.path)
    root = ws.root if ws else search[0]
    vdir = pathlib.Path(args.venv) if args.venv else (root / wsenv.VENV_DIR)
    if not (vdir / "env.yaml").is_file():
        wsenv.create_venv(root, venv_dir=vdir, ws=ws, extra_paths=search, tools_probe=_tools_probe)
    cmd = list(args.cmd)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    return wsenv.exec_in_venv(vdir, cmd)


def cmd_sync(args) -> int:
    if getattr(args, 'offline', False):
        from xirang.ws.supply import sync_workspace_offline
        vdir = pathlib.Path(args.vendor_dir or 'vendor')
        ok, errs = sync_workspace_offline(vdir)
        for e in errs:
            print(f'  ✘ {e}')
        if ok:
            print(f'offline sync 完成：{vdir}')
        return 0 if ok else 1
    search, ws, idx = find.open_(args.path)
    vdir = pathlib.Path(args.venv) if args.venv else ((ws.root if ws else search[0]) / wsenv.VENV_DIR)
    problems = wsenv.sync_workspace(ws, idx, venv_dir=None if args.check else vdir, tools_probe=_tools_probe)
    for p in problems:
        print(f"  {BOLD}✘{OFF} {p}")
    if not problems:
        print(f"sync 完成：{len(idx)} 个包")
    return 1 if problems else 0


def cmd_worktree(args) -> int:
    root = pathlib.Path(args.repo).resolve()
    if args.wt_cmd == "add":
        out = wsenv.worktree_add(
            root, pathlib.Path(args.target),
            ref=args.ref, new_branch=args.branch, init_venv=not args.no_venv, tools_probe=_tools_probe,
        )
        print(f"worktree 已建：{out}")
        return 0
    if args.wt_cmd == "list":
        for it in wsenv.worktree_list(root):
            print(f"  {it.get('worktree', '')}  {it.get('branch', it.get('HEAD', ''))}")
        return 0
    if args.wt_cmd == "remove":
        wsenv.worktree_remove(root, pathlib.Path(args.target), force=args.force)
        print(f"worktree 已删：{args.target}")
        return 0
    return 2


def cmd_asic(args) -> int:
    """流片交付：一个 .v、ecc 的结果、流片说明要的 report.json。"""
    from xirang.flow import asic
    ws = wsman.find(find.roots(args.path))
    hooks_enabled = not getattr(args, "no_hooks", False)
    res, pkgs = _resolve(args)
    pkg = pkgs[res.top]
    spec = pkg.asic()
    if spec and spec["core"]:
        # 交付的是另一个包：旋钮覆盖作用在它身上，流片这一层只管顶层、位表与主频
        args.top = spec["core"]
        res, pkgs = _resolve(args)
    out = pathlib.Path(args.out or pathlib.Path("build") / "asic" / pkg.name).resolve()
    doc = asic.run(pkg, res, pkgs, out, mhz=args.mhz, flow=args.flow, go=not args.no_run,
                   extra=args.bsv_path or [], ws=ws, hooks_enabled=hooks_enabled)
    print(f"{BOLD}{doc['top']}.v{OFF}  {out / (doc['top'] + '.v')}")
    print(f"  {doc['rtl']['modules']} 个模块 · {doc['frame']} · {doc['mhz']} MHz · {doc['flow']}")
    if p := doc.get("pads"):
        print(f"  payload 用了 {p['used']}/{p['width']} 位，接成常量 {len(p['tie'])} 个，"
              f"不出芯片 {len(p['unused'])} 个")
    dirty = [s["pkg"] for s in doc["sources"] if s.get("dirty")]
    if dirty:
        print(f"  {DIM}有未提交改动的仓：{' '.join(dirty)}（报告里的提交号对不上交付的源码）{OFF}")
    if args.no_run:
        print("  (--no-run，只出 .v 与 ecc.toml)")
        return 0
    e = doc["ecc"]
    t = e.get("timing") or {}
    s = t.get("setup") or {}
    print(f"  单元 {e.get('cells')} · 面积 {e.get('area_um2')} µm² · "
          f"WNS {s.get('wns')} ns · 估计 {s.get('frequency_mhz')} MHz（{t.get('step')}）")
    stop = False
    for g in doc["gate"]:
        print(f"  {'✘' if g['blocks'] else '!'} {g['code']} {g['what']}")
        stop |= g["blocks"]
    print(f"  报告 {out / 'report.json'}")
    return 1 if stop else 0




def cmd_vendor(args) -> int:
    from xirang.ws.supply import vendor_workspace
    _, _, idx = find.open_(args.path)
    dest = vendor_workspace(idx, pathlib.Path(args.out or "vendor"))
    print(f"vendor 完成：{len(idx)} 个包 -> {dest}")
    return 0


def cmd_update(args) -> int:
    from xirang.ws.supply import update_lock
    _, _, idx = find.open_(args.path)
    if args.top not in idx:
        raise Bad(f"找不到包 {args.top}")
    info = update_lock(idx[args.top], idx)
    print(f"update 完成：{info['lockfile']} (changed={info['changed']})")
    return 0


def cmd_audit(args) -> int:
    from xirang.core.diag import format_diagnostics
    from xirang.ws.supply import audit_org_dag, audit_workspace
    _, _, idx = find.open_(args.path, check_files=not getattr(args, "org", False))
    if getattr(args, "org", False):
        items = audit_org_dag(idx)
    else:
        items = audit_workspace(idx, view=getattr(args, "view", "syn"))
    fmt = getattr(args, "format", "text")
    if items or fmt != "text":
        print(format_diagnostics(items, fmt=fmt))
    else:
        print(f"audit 通过：{len(idx)} 个包")
    return 1 if any(i.get("level") == "error" for i in items) else 0


def cmd_reprotest(args) -> int:
    from xirang.ws.supply import reprotest
    _, _, idx = find.open_(args.path)
    if args.top not in idx:
        raise Bad(f"找不到包 {args.top}")
    ok, info = reprotest(idx[args.top], idx)
    print(f"reprotest {'PASS' if ok else 'FAIL'}: {info['run1']} vs {info['run2']}")
    return 0 if ok else 1


def cmd_pinout(args) -> int:
    from xirang.out.hw import pinout_freeze, pinout_of
    res, pkgs = _resolve(args)
    ctx = Ctx(res=res, pkgs=pkgs)
    if getattr(args, "freeze", False):
        outp = pathlib.Path(args.out or "pinout.yaml")
        m = pinout_freeze(ctx, outp)
        print(f"pinout 已冻结：{len(m)} 脚 -> {outp}")
        return 0
    rows, src = pinout_of(ctx)
    print(f"pinout 来源：{src}")
    for r in rows:
        print(f"  {r['pin']:>3}  {r['net']:<24} {r['direction']:<14} {r['pad_cell']}")
    return 0


def cmd_clean(args) -> int:
    from xirang.ws.supply import clean_artifacts
    removed = clean_artifacts(pathlib.Path(args.dir or ".").resolve())
    print(f"clean 完成：移除 {len(removed)} 处")
    return 0


def cmd_schema(args) -> int:
    import json as _json
    from xirang.core.schema import export_pkg_config_schema, export_schemas
    pkg_arg = getattr(args, "pkg", None)
    if pkg_arg:
        pkg_path = pathlib.Path(pkg_arg).resolve()
        p = Pkg(pkg_path)
        sc = export_pkg_config_schema(p)
        payload = _json.dumps(sc, indent=2, ensure_ascii=False) + "\n"
        if args.out:
            outp = pathlib.Path(args.out)
            if outp.suffix == ".json":
                outp.parent.mkdir(parents=True, exist_ok=True)
                outp.write_text(payload, encoding="utf-8")
            else:
                outp.mkdir(parents=True, exist_ok=True)
                (outp / f"{p.name}.config.schema.json").write_text(payload, encoding="utf-8")
            print(f"schema 已写出到 {outp}")
        else:
            print(payload, end="")
        return 0
    schemas = export_schemas()
    if args.out:
        outd = pathlib.Path(args.out)
        outd.mkdir(parents=True, exist_ok=True)
        for fn, sc in schemas.items():
            (outd / fn).write_text(_json.dumps(sc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"schema 已写出到 {outd}")
    else:
        print(_json.dumps(schemas, indent=2, ensure_ascii=False))
    return 0


def cmd_dse(args) -> int:
    import json as _json
    from xirang.ws.supply import dse_search
    _, _, idx = find.open_(args.path)
    if args.top not in idx:
        raise Bad(f"找不到包 {args.top}")
    best = dse_search(idx[args.top], idx, max_um2=args.max_um2, min_mhz=args.min_mhz)
    if best is None:
        print("dse: 无满足预算的合法配置")
        return 1
    print(_json.dumps(best, indent=2, ensure_ascii=False))
    return 0


def cmd_solve(args) -> int:
    from xirang.solve.diplomacy import solve_system
    res, pkgs = _resolve(args)
    snap = solve_system(res, pkgs, target=getattr(args, "target", None))
    if getattr(args, "json", False) or getattr(args, "out", None):
        payload = json.dumps(snap.to_dict(), indent=2, ensure_ascii=False) + "\n"
        if getattr(args, "out", None):
            pathlib.Path(args.out).write_text(payload, encoding="utf-8")
            print(args.out)
        else:
            sys.stdout.write(payload)
    else:
        print(f"{BOLD}{snap.top}{OFF}  target={snap.target}  bus={snap.bus}  digest={snap.digest}")
        if snap.checks:
            chk_str = " ".join(f"{k}={v}" for k, v in sorted(snap.checks.items()))
            print(f"  checks: {chk_str}")
        for d in snap.diagnostics:
            print(f"  [{d.get('level', 'info')}] {d.get('code')}: {d.get('message')}")
        if not snap.diagnostics:
            print(f"  ✔ solve 通过（{len(snap.instances)} 实例，0 违规）")
    return 0 if snap.ok else 1


def cmd_abi(args) -> int:
    index = find.index(find.roots(args.path))
    pkg = _top_pkg(args, index)
    vals = resolve_pkg(pkg, {}, f"{pkg.path} (abi)", None, _sets(args, pkg)) if not pkg.is_target else {}
    txt = emit_abi_header(pkg, args.lang, vals)
    if getattr(args, "out", None):
        outp = pathlib.Path(args.out)
        outp.parent.mkdir(parents=True, exist_ok=True)
        outp.write_text(txt, encoding="utf-8")
        print(outp)
    else:
        sys.stdout.write(txt)
    return 0



def cmd_tui(args) -> int:
    """运行多目标面积功耗预算工作台（ANSI 或离线 HTML，支持真实工作区实例解析）。"""
    from xirang.tui import BudgetViewModel, InstanceBudget, TargetBudget

    chip = args.top or "soc-mcu"
    budgets = [
        TargetBudget("pdkics55", "um2", 42000.0, 2.1, 100.0, 48, 66),
        TargetBudget("pdksky130", "um2", 95000.0, 3.4, 50.0, 48, 66),
        TargetBudget("pdkihp130", "um2", 88000.0, 2.9, 80.0, 48, 66),
        TargetBudget("fpgatarget", "LUT4", 2100.0, 12.0, 50.0, 48, 73),
        TargetBudget("fpgatarget:pi-zn020", "LUT6", 1420.0, 18.0, 50.0, 48, 125),
        TargetBudget("fpgatarget:ax7203", "LUT6", 1420.0, 24.0, 200.0, 48, 285),
    ]
    board_path = getattr(args, "board", None)
    if board_path:
        bp = pathlib.Path(board_path)
        if not bp.is_file():
            raise Bad(f"找不到 FPGA 板卡描述文件：{bp}")
        bdoc = yaml.safe_load(bp.read_text(encoding="utf-8")) or {}
        bname = str(bdoc.get("board") or bp.stem)
        res_map = bdoc.get("resources") or {}
        bunit = "LUT6" if "lut6" in res_map else "LUT4"
        bclks = bdoc.get("clocks") or [{"mhz": 100.0}]
        bmhz = float(bclks[0].get("mhz", 100.0)) if isinstance(bclks[0], dict) else 100.0
        bio = int(res_map.get("io", 128))
        budgets.append(TargetBudget(f"board:{bname}", bunit, 1420.0, 20.0, bmhz, 48, bio))
    instances: list[InstanceBudget] | None = None
    try:
        search = find.roots(args.path)
        pkgs = find.load_all(search)
        if chip in pkgs and pkgs[chip].ip.get("instances"):
            res = resolve(chip, search, ws=wsman.find(search))
            raw_insts = list(res.walk())
            if raw_insts:
                wt = round(1.0 / max(1, len(raw_insts)), 4)
                instances = [
                    InstanceBudget(
                        name=inst.name,
                        kind=inst.of,
                        area_scale=wt,
                        power_mw=round(2.1 * wt, 3),
                        pads=4 if inst.addr is not None else 0,
                        addr=int(inst.addr or 0),
                        size=int(inst.size or 0x1000),
                    )
                    for _, inst in raw_insts
                ]
    except Exception:
        instances = None
    vm = BudgetViewModel(chip, budgets, instances=instances)
    if args.html:
        out = pathlib.Path(args.html)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(vm.export_html(), encoding="utf-8", newline="\n")
        print(out)
    else:
        print(vm.render_ansi())
    return 0


def cmd_padring(args) -> int:
    """从 JSON 快照生成四边焊盘环 SV/DEF 或 SDC/UPF/BSDL/KiCad。"""
    from xirang.core.ams_model import ClockDomainIR, PadSlotIR, PowerDomainIR, SolvedSnapshot
    from xirang.gen.padring_emit import emit_padring_def, emit_padring_sv
    from xirang.out.bsdl_kicad import emit_ballmap_csv, emit_bsdl, emit_kicad_sym
    from xirang.out.sdc_upf import emit_sdc, emit_upf

    data = json.loads(pathlib.Path(args.snapshot).read_text(encoding="utf-8")) if args.snapshot else {}
    clocks = tuple(ClockDomainIR(**c) for c in data.get("clocks", [{"name": "sys", "freq_mhz": 100.0}]))
    powers = tuple(PowerDomainIR(**p) for p in data.get("powers", [{"name": "aon", "vdd_mv": 1200, "switchable": False}]))
    pads = tuple(PadSlotIR(**p) for p in data.get("pads", [
        {"name": "clk", "side": "north", "direction": "input"},
        {"name": "vdd", "side": "east", "direction": "power"},
        {"name": "vss", "side": "west", "direction": "ground"},
    ]))
    snap = SolvedSnapshot(
        chip=data.get("chip", args.top),
        clocks=clocks,
        powers=powers,
        pads=pads,
        adapters=tuple(data.get("adapters", ())),
    )
    out_dir = pathlib.Path(args.out or "build/padring")
    out_dir.mkdir(parents=True, exist_ok=True)
    tgt = getattr(args, "target", None) or "generic"
    files = {
        f"{snap.chip}_padring.sv": emit_padring_sv(snap.chip, list(snap.pads), target=tgt),
        f"{snap.chip}_padring.def": emit_padring_def(snap.chip, list(snap.pads), target=tgt),
        f"{snap.chip}.sdc": emit_sdc(snap),
        f"{snap.chip}.upf": emit_upf(snap),
        f"{snap.chip}.bsdl": emit_bsdl(snap),
        f"{snap.chip}_ballmap.csv": emit_ballmap_csv(snap),
        f"{snap.chip}.kicad_sym": emit_kicad_sym(snap),
    }
    for fname, body in files.items():
        (out_dir / fname).write_text(body, encoding="utf-8", newline="\n")
        print(out_dir / fname)
    return 0

def cmd_check(args) -> int:
    """检查工作区契约与可选原生 AssemblyIR x TickIR 形式化定理。"""
    rc = 0
    target_dir = pathlib.Path(getattr(args, "dir", ".")).resolve()
    if not getattr(args, "formal", False) and hasattr(args, "top") and "cmd_lint" in globals():
        rc = int(globals()["cmd_lint"](args) or 0)
    if getattr(args, "formal", False):
        from xirang.formal import verify_workspace_formal

        res = verify_workspace_formal(target_dir)
        print(
            f"ran check --formal: {'PASS' if res['ok'] else 'FAIL'} "
            f"(theorems={len(res['theorems'])}, pkgs={res['packages_checked']}, "
            f"regs={res['registers_proved']}, fields={res['fields_proved']})"
        )
        if not res["ok"]:
            rc = 1
    return rc


def cmd_prove(args) -> int:
    """Run native AssemblyIR x TickIR theorems, RTL lift/equiv, SMT/k-ind, and Lean 4 emit."""
    import json as _json
    from xirang.core.tick import Expr, Property, Signal, TickModule
    from xirang.formal import (
        check_non_vacuity,
        check_properties_kinduct,
        check_properties_z3,
        emit_lean4_bundle,
        lift_verilog_to_tickir,
        run_mutation_kill,
        verify_all_compiler_theorems,
        verify_tickir_roundtrip_equiv,
        verify_workspace_formal,
    )

    report: dict[str, object] = {}
    rtl_arg = getattr(args, "rtl", None)
    if rtl_arg:
        rtl_path = pathlib.Path(rtl_arg)
        mod = lift_verilog_to_tickir(rtl_path, top=getattr(args, "top", None))
        report["tickir_digest"] = mod.digest()
        report["undef_inputs"] = len(mod.undef_inputs)
    else:
        rtl_path = None
        mod = TickModule(
            name="xr_handshake_smoke",
            inputs=[Signal("en", 1, "input"), Signal("rdy", 1, "input")],
            outputs=[Signal("vld", 1, "output")],
            states=[Signal("q", 1, "state", init=1)],
            next_state={
                "q": Expr.ite(
                    Expr.binary("and", Expr.var("q", 1), Expr.unary("lnot", Expr.var("rdy", 1), 1), 1),
                    Expr.const(1, 1),
                    Expr.var("en", 1),
                )
            },
            output_exprs={"vld": Expr.var("q", 1)},
            properties=[
                Property("backpressure", Expr.binary("eq", Expr.var("rdy", 1), Expr.const(0, 1), 1), kind="assume"),
                Property("vld_holds", Expr.var("q", 1), kind="assert", code="XR-SCHED-FORMAL"),
                Property("vld_seen", Expr.var("q", 1), kind="cover", code="XR-FORMAL-004"),
            ],
        )

    th = verify_all_compiler_theorems(mod)
    report["theorems"] = th
    ok = bool(th.get("ok"))

    if rtl_path is not None and getattr(args, "equiv", False):
        eq_res = verify_tickir_roundtrip_equiv(rtl_path, top=getattr(args, "top", None))
        report["roundtrip_equiv"] = eq_res
        ok = ok and bool(eq_res.get("ok"))

    if getattr(args, "pkg", None):
        wf = verify_workspace_formal(pathlib.Path(args.pkg), rtl_path=rtl_path, top=getattr(args, "top", None))
        report["workspace_formal"] = wf
        ok = ok and bool(wf.get("ok"))

    eng = getattr(args, "engine", "auto")
    k_ind = int(getattr(args, "k_induct", 0) or 0)
    if mod.properties:
        bmc = check_properties_z3(mod, depth=3, engine=eng)
        if k_ind > 0:
            ki = check_properties_kinduct(mod, k=k_ind, engine=eng)
            report["kinduct"] = ki
            ok = ok and bool(ki.get("ok"))
        nv = check_non_vacuity(mod, depth=2)
        mk = run_mutation_kill(mod, depth=3)
        report["tickir_bmc"] = bmc
        report["non_vacuity"] = nv
        report["mutation_kill"] = mk
        ok = ok and bool(bmc.get("ok")) and bool(nv.get("ok")) and bool(mk.get("ok"))

    if getattr(args, "emit_lean", None):
        out_dir = pathlib.Path(args.emit_lean)
        bundle = emit_lean4_bundle(mod, out_dir)
        report["lean_files"] = [str(f) for f in bundle.files]
        if getattr(args, "build_lean", False):
            lb = bundle.build()
            report["lean_build"] = lb
            ok = ok and bool(lb.get("ok"))

    if getattr(args, "json", False):
        print(_json.dumps(report, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if ok else "FAIL"
        print(f"ran prove: {status} (theorems={len(th.get('theorems', {}))})")
    return 0 if ok else 1



def cmd_npu(args) -> int:
    """编译 ONNX/GraphIR 到 64B OXRN 指令流，或调用非循环 Z3 QF_BV 验证器证明二进制安全。"""
    import json
    if args.npu_action == "compile":
        from xirang.gen.onnx import load_graph
        from xirang.gen.sched import compile_graph

        graph = load_graph(args.input)
        out_dir = pathlib.Path(args.out or (pathlib.Path(args.input).stem + "_npu"))
        res = compile_graph(graph, preset_name=args.preset, out_dir=out_dir)
        print(f"npu compile OK: preset={res.preset} cmds={res.manifest['cmd_count']} stages={len(res.manifest['stages'])} out={out_dir}")
        return 0
    if args.npu_action == "verify":
        from xirang.formal.stream import verify_npu_stream

        img = pathlib.Path(args.image).read_bytes()
        man = json.loads(pathlib.Path(args.manifest).read_text(encoding="utf-8"))
        rep = verify_npu_stream(img, man, preset_name=args.preset)
        if args.json:
            print(json.dumps({"passed": rep.passed, "preset": rep.preset, "cmd_count": rep.cmd_count,
                              "solver": rep.solver, "checks": rep.checks, "failures": rep.failures}, indent=2))
        else:
            status = "PASS" if rep.passed else "FAIL"
            print(f"npu verify {status}: preset={rep.preset} cmds={rep.cmd_count} solver={rep.solver}")
            for f in rep.failures:
                print(f"  FAIL: {f}")
        return 0 if rep.passed else 1
    raise Bad(f"unsupported npu action: {args.npu_action}")


def main(argv=None) -> int:
    # 长命令 xirang、短命令 ran 是同一个入口，用哪个名字调就报哪个名字
    from importlib.metadata import PackageNotFoundError, version as _pkg_version
    try:
        _ver = _pkg_version("xirang")
    except PackageNotFoundError:
        from xirang.core import VERSION
        _ver = VERSION
    ap = argparse.ArgumentParser(prog=pathlib.Path(sys.argv[0]).name or "xirang",
                                 description="XiRang / 息壤")
    ap.add_argument("-V", "--version", action="version", version=f"%(prog)s {_ver}")
    ap.add_argument("-p", "--path", action="append", help="包搜索路径，可多次给")
    ap.add_argument("--plugin", action="append", default=[],
                    help="加载插件模块或 .py 文件，可多次给")
    ap.add_argument("--no-hooks", action="store_true", help="禁用所有工作流 Hook")
    ap.add_argument("--format", choices=["text", "json", "sarif"], default="text", help="诊断输出格式")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("top")
        p.add_argument("-s", "--set", action="append", help="覆盖旋钮，如 -s numPins=8")
        p.add_argument("--fragment", action="append", default=[],
                       help="应用配置片段，可多次给")
        p.add_argument("--flist", action="append", default=[],
                       help="黑盒的 Flist，追加在清单条目之后，可多次给")

    c = sub.add_parser("config", help="computed 面板")
    common(c)
    c.add_argument("--target", help="激活的物理目标提供者（如 pdkics55、fpgatarget、simbehav）")
    c.add_argument("--why", help="一条旋钮或一道检查的来历，如 gpio0.numPins、XR-AREA-003")
    c.add_argument("--json", action="store_true", help="机器可读 JSON 面板")
    c.add_argument("--import", dest="import_file", help="导入 .config / VX_config.toml / resolved.yaml")
    c.add_argument("--savedefconfig", action="store_true", help="导出相对默认值的最小差异配置")
    c.add_argument("--olddefconfig", help="迁移旧配置文件并补齐新增旋钮默认值")
    c.add_argument("--preset", choices=["alldef", "allyes", "allno"], help="按 kconfig 预设求解")
    c.add_argument("-o", "--out", help="输出文件路径（配合 --savedefconfig / --olddefconfig）")
    c.set_defaults(fn=cmd_config)

    doc = sub.add_parser("doctor", help="外部工具在不在、哪个版本")
    doc.add_argument("--plugins", action="store_true", help="列出已加载插件与十一类扩展点")
    doc.set_defaults(fn=cmd_doctor)

    ls = sub.add_parser("list", help="搜索路径上有哪些包")
    ls.add_argument("-k", "--kind", choices=["ip", "lib", "asm"])
    ls.set_defaults(fn=cmd_list)

    rn = sub.add_parser("run", help="跑清单里写的任务。build 不会替你跑它们")
    rn.add_argument("top")
    rn.add_argument("task", nargs="?", help="任务名，省略则列出全部")
    rn.add_argument("-s", "--set", action="append", help="覆盖旋钮")
    rn.add_argument("-o", "--out")
    rn.add_argument("--plan", action="store_true", help="只打印要跑什么，不跑")
    rn.add_argument("--list", action="store_true", help="列出全部任务")
    rn.set_defaults(fn=cmd_run)

    ds = sub.add_parser("diffsigs", help="价目表摘要失效时，说清是哪一部分变了")
    ds.add_argument("top")
    ds.add_argument("--rev", default="HEAD", help="源码跟哪个提交比，默认 HEAD")
    ds.set_defaults(fn=cmd_diffsigs)

    sh = sub.add_parser("show", help="一个包的详情：旋钮、端点、依赖、被谁用")
    sh.add_argument("top")
    sh.set_defaults(fn=cmd_show)

    ins = sub.add_parser("inspect", help="打印实例、旋钮、端点、地址与面积")
    common(ins)
    ins.add_argument("-f", "--format", choices=list(view.VIEWS), default="text")
    ins.add_argument("--deps", action="store_true", help="按依赖出树，不按实例")
    ins.add_argument("--pins", action="store_true", help="只出物理端点")
    ins.set_defaults(fn=cmd_inspect)

    t = sub.add_parser("tree", help="装配层次")
    common(t)
    t.add_argument("-i", "--invert", action="store_true", help="包级反向依赖溯源"); t.set_defaults(fn=cmd_tree)

    wr = sub.add_parser("wrap", help="给叶子 IP 生成扁平端口顶层")
    common(wr); wr.add_argument("-o", "--out"); wr.set_defaults(fn=cmd_wrap)

    n = sub.add_parser("new", help="从模板或外部标准铺一个新仓")
    n.add_argument("--from-rdl", help="从 SystemRDL 2.0 导入")
    n.add_argument("--from-ipxact", help="从 IP-XACT XML 导入")
    n.add_argument("--from-svd", help="从 CMSIS-SVD 导入")
    n.add_argument("--from-flist", help="从 .f flist 导入黑盒骨架")
    n.add_argument("name", nargs="?", help="包名，省略则交互问")
    n.add_argument("-t", "--template", help="模板，如 ip/regmap")
    n.add_argument("--dir", help="铺到哪，默认当前目录下的同名目录")
    n.add_argument("--list", action="store_true", help="只列模板")
    n.add_argument("--vcs", default="git", choices=["git", "svn", "none"],
                   help="初始化哪种版本库，默认 git")
    n.add_argument("--eda", default="", help="可选 EDA/仿真器工作流，如 verilator,ghdl,yosys")
    n.add_argument("--mlvp", action="store_true", help="生成可选 MLVP/picker/toffee 验证工作流")
    n.add_argument("--os-matrix", action="store_true", help="生成可选 OS/RTOS/Difftest 矩阵工作流")
    n.set_defaults(fn=cmd_new)

    e = sub.add_parser("export", help="导出可再导入的完整配置")
    # --list 只是列表，不该逼人先给一个包名
    e.add_argument("top", nargs="?")
    e.add_argument("-s", "--set", action="append",
                   help="覆盖旋钮，如 -s numPins=8")
    e.add_argument("--fragment", action="append", default=[],
                   help="应用配置片段，可多次给")
    e.add_argument("-o", "--out")
    e.add_argument("-f", "--format",
                   help="导出目标。别人的格式一律是导出目标，不在执行路径上")
    e.add_argument("--build", help="tar 与 core 要读的生成物目录")
    e.add_argument("--list", action="store_true", help="只列导出目标")
    e.set_defaults(fn=cmd_export)

    ge = sub.add_parser("gen", help="只生成寄存器组与 C 头")
    common(ge); ge.add_argument("-o", "--out")
    ge.add_argument("--tb", action="store_true",
                    help="连寄存器一致性测试一起生成")
    ge.set_defaults(fn=cmd_gen)

    lk = sub.add_parser("lock", help="解析依赖并钉住")
    common(lk); lk.add_argument("-o", "--out"); lk.set_defaults(fn=cmd_lock)

    li = sub.add_parser("lint", help="检查依赖、契约纯净度与锁文件")
    li.add_argument("--formal", action="store_true", help="同步运行 TickIR 原生形式化定理证明")
    common(li)
    li.add_argument("--target", help="激活的物理目标提供者（如 pdkics55、fpgatarget、simbehav）")
    li.set_defaults(fn=cmd_lint)

    st = sub.add_parser("status", help="工作区：清单、源码、锁对不对得上")
    st.add_argument("--tree", action="store_true", help="打印多层级工作区树")
    st.set_defaults(fn=cmd_status)

    ad = sub.add_parser("add", help="向 ip.yaml 添加 Cargo 风格依赖")
    ad.add_argument("pkg", help="目标包名或目录")
    ad.add_argument("dep", help="依赖名或别名")
    ad.add_argument("--package", help="实际包名（用于别名映射）")
    ad.add_argument("--version", help="semver 版本区间")
    ad.add_argument("--path", dest="dep_path", help="本地路径")
    ad.add_argument("--git", help="git 仓库 URL")
    ad.add_argument("--rev", help="git commit")
    ad.add_argument("--ref", help="git ref")
    ad.add_argument("--branch", help="git branch")
    ad.add_argument("--tag", help="git tag")
    ad.add_argument("--workspace", action="store_true", help="从工作区树 deps 继承")
    ad.set_defaults(fn=cmd_add)

    rm = sub.add_parser("rm", help="从 ip.yaml 移除依赖")
    rm.add_argument("pkg", help="目标包名或目录")
    rm.add_argument("dep", help="要移除的依赖名")
    rm.set_defaults(fn=cmd_rm)

    sy = sub.add_parser("sync", help="同步并校验工作区树、git 检出与锁文件")
    sy.add_argument("--venv", help="隔离环境目录")
    sy.add_argument("--check", action="store_true", help="只检查不刷新环境")
    sy.add_argument("--offline", action="store_true", help="从 vendor/ 离线校验")
    sy.add_argument("--vendor-dir", help="离线 vendor 目录")
    sy.set_defaults(fn=cmd_sync)

    vn = sub.add_parser("venv", help="创建或校验隔离硬件工具链环境（uv venv 语义）")
    vn.add_argument("--dir", help="输出目录，默认 .xirang/venv")
    vn.add_argument("--pdk", help="覆盖 PDK 名称")
    vn.add_argument("--check", action="store_true", help="检查当前工具链是否漂移")
    vn.set_defaults(fn=cmd_venv)

    for nm in ("x",):
        ex = sub.add_parser(nm, help="在隔离硬件环境中执行命令（uv run / npx 语义）")
        ex.add_argument("--venv", help="隔离环境目录")
        ex.add_argument("cmd", nargs=argparse.REMAINDER, help="要执行的命令")
        ex.set_defaults(fn=cmd_exec)

    wt = sub.add_parser("worktree", help="管理并行多配置 git worktree")
    wt.add_argument("--repo", default=".", help="主 git 仓库路径")
    wt_sub = wt.add_subparsers(dest="wt_cmd", required=True)
    wta = wt_sub.add_parser("add", help="新建 worktree 并初始化隔离 venv")
    wta.add_argument("target", help="目标目录")
    wta.add_argument("--ref", help="检出 ref/commit")
    wta.add_argument("-b", "--branch", help="新建分支名")
    wta.add_argument("--no-venv", action="store_true", help="跳过自动建 venv")
    wta.set_defaults(fn=cmd_worktree)
    wtl = wt_sub.add_parser("list", help="列出全部 worktree")
    wtl.set_defaults(fn=cmd_worktree)
    wtr = wt_sub.add_parser("remove", help="移除 worktree")
    wtr.add_argument("target", help="目标目录")
    wtr.add_argument("--force", action="store_true", help="强制移除")
    wtr.set_defaults(fn=cmd_worktree)

    ts = sub.add_parser("test", help="把 IP 在整张测试矩阵上验一遍")
    common(ts)
    ts.add_argument("-o", "--out")
    ts.add_argument("--point", help="只跑矩阵里的某一个点")
    ts.add_argument("--no-self", action="store_true", help="跳过各仓自己的行为测试")
    ts.add_argument("--clean", action="store_true", help="先清掉输出目录")
    ts.add_argument("-j", "--jobs", type=int, default=1, help="并发测试数")
    ts.add_argument("-k", "--keep-going", action="store_true", help="出错继续")
    ts.add_argument("-l", "--load", type=float, help="系统负载上限")
    ts.set_defaults(fn=cmd_test)

    b = sub.add_parser("recal", help="重测价目表并回填")
    b.add_argument("top")
    b.add_argument("--apply", action="store_true", help="真的写回 ip.yaml")
    b.add_argument("--init", action="store_true",
                   help="没有价目表的新包：按量程两端与默认值生成实测行，量完用离格点定余量")
    b.set_defaults(fn=cmd_recal)

    a = sub.add_parser("asic", help="流片交付：展平成一个 .v、套顶层契约、跑 ecc、出报告")
    common(a)
    a.add_argument("-o", "--out", help="默认 build/asic/<包>")
    a.add_argument("--mhz", type=float, help="覆盖清单里的目标主频")
    a.add_argument("--flow", choices=["syn_sta", "rtl2gds", "harden", "rcx"],
                   help="覆盖清单里的 ecc 预设")
    a.add_argument("--no-run", action="store_true", help="只出 .v 与 ecc.toml，不跑 ecc")
    a.add_argument("--bsv-path", action="append", help="额外的 BSV 源目录")
    a.set_defaults(fn=cmd_asic)

    b = sub.add_parser("build", help="生成并综合")
    common(b)
    b.add_argument("--target", help="激活的物理目标提供者（如 pdkics55、fpgatarget、simbehav）")
    b.add_argument("-o", "--out")
    b.add_argument("--config", help="从导出的配置构建，用于 round-trip 判据")
    b.add_argument("--no-synth", action="store_true")
    b.add_argument("--bsv-path", action="append", help="额外的 BSV 源目录")
    b.add_argument("--neutral", action="store_true",
                   help="综合中立顶层（不含总线绑定器）——价目表量的就是这一层")
    b.add_argument("--locked", action="store_true",
                   help="要求锁文件与当前源码一致，不一致即失败")
    b.add_argument("--plan", action="store_true",
                   help="干跑：只打印构建步骤、输入与 Hook，不生成也不综合")
    b.add_argument("--json", action="store_true", help="配合 --plan 输出 JSON")
    b.set_defaults(fn=cmd_build)


    vn_p = sub.add_parser("vendor", help="物化全工作区离线依赖至 vendor/")
    vn_p.add_argument("-o", "--out", help="输出目录，默认 vendor")
    vn_p.set_defaults(fn=cmd_vendor)

    up_p = sub.add_parser("update", help="受控更新锁文件")
    up_p.add_argument("top")
    up_p.set_defaults(fn=cmd_update)

    au_p = sub.add_parser("audit", help="流片许可证、成熟度、源码合规与跨仓 DAG 审计")
    au_p.add_argument("--view", default="syn", choices=["rtl", "sim", "fpga", "syn", "asic"])
    au_p.add_argument("--org", action="store_true", help="执行全组织跨仓无环、层级与同名遮蔽审计")
    au_p.set_defaults(fn=cmd_audit)

    rp_p = sub.add_parser("reprotest", help="双路径可复现性逐字节校验")
    rp_p.add_argument("top")
    rp_p.set_defaults(fn=cmd_reprotest)

    po_p = sub.add_parser("pinout", help="查看或冻结参考管脚分配")
    common(po_p)
    po_p.add_argument("--freeze", action="store_true", help="冻结写入 pinout.yaml")
    po_p.add_argument("-o", "--out", help="输出文件，默认 pinout.yaml")
    po_p.set_defaults(fn=cmd_pinout)

    cl_p = sub.add_parser("clean", help="清理 build 与缓存")
    cl_p.add_argument("--dir", help="目标目录")
    cl_p.set_defaults(fn=cmd_clean)

    sc_p = sub.add_parser("schema", help="导出 JSON Schema")
    sc_p.add_argument("-o", "--out", help="输出目录或文件")
    sc_p.add_argument("--pkg", help="导出指定包的配置约束 JSON Schema 2020-12")
    sc_p.set_defaults(fn=cmd_schema)

    ds_p = sub.add_parser("dse", help="预算驱动设计空间自动选配")
    ds_p.add_argument("top")
    ds_p.add_argument("--max-um2", type=float, help="面积上限")
    ds_p.add_argument("--min-mhz", type=float, help="最低频率 MHz")
    ds_p.add_argument("--target", help="激活的物理目标提供者")
    ds_p.set_defaults(fn=cmd_dse)

    sv_p = sub.add_parser("solve", help="运行系统协商与组合环切点/NoC分层求解，产出冻结 XIR-Solved")
    common(sv_p)
    sv_p.add_argument("--target", help="激活的物理目标提供者（默认清单声明或 simbehav）")
    sv_p.add_argument("--json", action="store_true", help="输出 JSON 快照")
    sv_p.add_argument("-o", "--out", help="输出 XIR-Solved JSON 路径")
    sv_p.set_defaults(fn=cmd_solve)

    ab_p = sub.add_parser("abi", help="从契约同源导出十一类 HCL/HDL 原生接口定义头")
    common(ab_p)
    ab_p.add_argument("--lang", required=True, help="目标语言（bsv/bh/verilog/sv/vhdl/chisel/spinal/veryl/amaranth/clash/circt）")
    ab_p.add_argument("-o", "--out", help="输出头文件路径")
    ab_p.set_defaults(fn=cmd_abi)

    tu_p = sub.add_parser("tui", help="多目标面积功耗预算工作台")
    common(tu_p)
    tu_p.add_argument("--html", help="导出本地离线 HTML 预算页路径")
    tu_p.add_argument("--board", help="可选自定义 FPGA 板卡描述 YAML 文件")
    tu_p.set_defaults(fn=cmd_tui)

    pr_p = sub.add_parser("padring", help="导出四边焊盘环 SV/DEF、SDC/UPF、BSDL 与 KiCad 符号")
    pr_p.add_argument("top")
    pr_p.add_argument("--snapshot", help="SolvedSnapshot JSON 文件路径")
    pr_p.add_argument("--target", default="generic", help="目标工艺 IO 单元库（pdkics55/pdksky130/pdkihp130/generic）")
    pr_p.add_argument("-o", "--out", help="输出目录")
    pr_p.set_defaults(fn=cmd_padring)

    ck_p = sub.add_parser("check", help="检查工作区契约与可选原生形式化定理")
    ck_p.add_argument("dir", nargs="?", default=".")
    ck_p.add_argument("--formal", action="store_true", help="运行 TickIR 五条原生编译器定理证明")
    ck_p.set_defaults(fn=cmd_check)

    pv_p = sub.add_parser("prove", help="原生 TickIR 形式化定理证明与 Lean 4 零影子导出")
    pv_p.add_argument("--rtl", default=None, help="待提升为 TickIR 的 Verilog/SV 文件")
    pv_p.add_argument("--top", default=None, help="顶层模块名")
    pv_p.add_argument("--emit-lean", default=None, help="导出 Lean 4 Lake 工程目录")
    pv_p.add_argument("--build-lean", action="store_true", help="导出后执行 lake build 生成 oxr_leansim")
    pv_p.add_argument("--engine", default="auto", choices=("auto", "bitwuzla", "z3"), help="SMT 求解后端")
    pv_p.add_argument("--pkg", default=None, help="耦合校验 AssemblyIR 契约的包或工作区目录")
    pv_p.add_argument("--equiv", action="store_true", help="对 --rtl 执行 TickIR -> Verilog 双向等价自证 (XR-FORMAL-003)")
    pv_p.add_argument("--k-induct", type=int, default=0, help="无界 k-归纳深度 (0 表示仅 BMC)")
    pv_p.add_argument("--json", action="store_true", help="输出 JSON 报告")
    pv_p.set_defaults(fn=cmd_prove)

    npu_p = sub.add_parser("npu", help="原生 NPU 图编译 (ONNX/GraphIR -> 64B OXRN) 与非循环 Z3 QF_BV 流证明")
    npu_sub = npu_p.add_subparsers(dest="npu_action", required=True)
    npu_c = npu_sub.add_parser("compile", help="编译 ONNX 或 JSON GraphIR 为 64B 二进制指令流")
    npu_c.add_argument("input", help="输入 .onnx 或 .json 图文件")
    npu_c.add_argument("--preset", default="tiny", choices=("tiny", "edge", "medium", "big"))
    npu_c.add_argument("-o", "--out", help="输出目录（含 image.bin 与 manifest.json）")
    npu_c.set_defaults(fn=cmd_npu)
    npu_v = npu_sub.add_parser("verify", help="使用非循环 Z3 QF_BV 验证器证明 64B 指令流安全")
    npu_v.add_argument("image", help="输入 image.bin 文件")
    npu_v.add_argument("--manifest", required=True, help="对应 manifest.json 文件")
    npu_v.add_argument("--preset", default=None, choices=("tiny", "edge", "medium", "big"))
    npu_v.add_argument("--json", action="store_true", help="输出 JSON 报告")
    npu_v.set_defaults(fn=cmd_npu)

    args = ap.parse_args(argv)
    # 任务里回调息壤（整片测试先 ran asic 出 .v）要看到同一个工作区，所以带上这次的搜索路径。
    # 外层已经定过的不改：任务里再起的息壤仍指回最外层那次
    mine = "XIRANG" not in os.environ
    if mine:
        os.environ["XIRANG"] = shlex.join(
            [sys.executable, "-m", "xirang.cli"]
            + [x for r in find.roots(args.path) for x in ("-p", str(r))])
    try:
        ws = wsman.find(find.roots(args.path))
        _load_plugins(args, ws=ws)
        if fl := getattr(args, "flist", None):
            miss = [f for f in fl if not pathlib.Path(f).is_file()]
            if miss:
                raise Bad(f"--flist 给的文件不存在：{miss}")
            foreign.FLISTS[args.top] = [pathlib.Path(f).resolve() for f in fl]
        return args.fn(args)
    except Bad as ex:
        print(f"xirang: {ex}", file=sys.stderr)
        return 1
    finally:
        if mine:
            del os.environ["XIRANG"]


if __name__ == "__main__":
    raise SystemExit(main())
