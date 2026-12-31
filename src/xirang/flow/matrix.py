"""把一个叶子 IP 在整张矩阵上验一遍。

一个 IP 在默认配置下过了，不等于它在别的配置下也过——门控写漏了的表现恰恰是
「关掉了硬件还在」，那只有把那一个开关单独关掉才看得见。
"""
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys

from xirang.area.check import flat_param, noprice, uncosted, unmeasured
from xirang.back import iv
from xirang.back.sim import schedule, sim
from xirang.core import diag, ext
from xirang.core.manifest import GEN_HW, GEN_SW, GEN_TEST, Bad, Pkg
from xirang.core.matrix import points
from xirang.core.resolve import resolve_pkg
from xirang.core.when import match_when
from xirang.gen import foreign
from xirang.gen.check import dead_inputs, no_overlap, unused_methods
from xirang.gen.regmap import generate as gen_regmap
from xirang.gen.tb import regs_tb
from xirang.gen.wrap import neutral

from . import tasks
from .logs import first_err, tail
from .report import Mark, Matrix, Row


# 一个检查号配一个判据函数。加一道检查只加一行，不改结构
CHECKS = (("XR-AREA-002", flat_param), ("XR-AREA-003", uncosted),
          ("XR-AREA-006", noprice),
          ("XR-AREA-005", unmeasured), ("XR-WIRE-001", dead_inputs),
          ("XR-ADDR-001", no_overlap))


def route(found, layers) -> tuple[list[str], list[str]]:
    """把查出来的东西分成「挡路的」与「只报的」。只有 error 挡路。"""
    stop: list[str] = []
    note: list[str] = []
    for code, msg in found:
        lv, why = diag.resolve(code, layers)
        if lv is diag.Level.noshow:
            continue
        line = f"{code} {msg}" + ("" if why == "默认" else f"（{lv.name}，来自{why}）")
        (stop if diag.blocks(lv) else note).append(line)
    return stop, note


def tb_gens(pkg: Pkg) -> list[pathlib.Path]:
    d = next((x for x in pkg.dirs("htest") if x.is_dir()), pkg.root / GEN_TEST)
    return sorted(d.glob("mk*.py")) if d.is_dir() else []


def run_gens(pkg: Pkg, dest: pathlib.Path, lbl: str,
             knobs: dict[str, object]) -> str | None:
    """跑各仓自己的测试台生成脚本。

    第二个参数是这一点的旋钮，认矩阵的脚本会照它改名与改期望，不认的照旧
    生成同一份——内容一模一样的点不重复跑，于是「把测试台升级成认矩阵的」
    是一处纯局部的改动，不牵动工具。
    """
    dest.mkdir(parents=True, exist_ok=True)
    arg = json.dumps({"label": lbl, "knobs": knobs}, ensure_ascii=False)
    for g in tb_gens(pkg):
        r = subprocess.run([sys.executable, str(g), str(dest), arg],
                           cwd=str(g.parent), capture_output=True, text=True)
        if r.returncode != 0:
            return f"{g.name} 没跑成：{(r.stdout + r.stderr)[-800:]}"
    return None


def digest(d: pathlib.Path) -> str:
    h = hashlib.sha256()
    for f in sorted(d.glob("*.bsv")):
        h.update(f.name.encode())
        h.update(f.read_bytes())
    return h.hexdigest()[:16]


def run(pkg: Pkg, index: dict[str, Pkg], *, out: pathlib.Path,
        clean: bool = False, point: str | None = None,
        self_tb: bool = True, ws=None, assembly=None,
        hooks_enabled: bool = True, jobs: int = 1,
        keep_going: bool = False, max_load: float | None = None) -> Matrix:
    if out.exists() and clean:
        shutil.rmtree(out)
    (out / GEN_HW).mkdir(parents=True, exist_ok=True)
    (out / "sw").mkdir(parents=True, exist_ok=True)
    # 寄存器组本身不随配置变——配置是例化时给的，所以只生成一次
    if pkg.regmap:
        gen_regmap(pkg, out / GEN_HW, out / GEN_SW)
    src = [str(d) for q in index.values() for d in q.dirs("hwsrc")]
    work = out / "b"
    work.mkdir(parents=True, exist_ok=True)
    # hwsrc 里也放黑盒自己带的 Verilog（适配模块、手写的通道），有 Bluespec 源码才走调度那几步
    has_bsv = any(f.suffix in (".bsv", ".bs") for d in pkg.dirs("hwsrc") if d.is_dir() for f in d.iterdir())
    cap = pkg.name[:1].upper() + pkg.name[1:]

    rep = Matrix(name=pkg.name)
    found = [(c, m) for c, fn in CHECKS for m in fn(pkg)]
    # 黑盒：拿展开之后的端口表回来核对声明。参数投影没生效是静默的，
    # 后端会照上游默认值去量，面积与时序量的是另一颗核
    if pkg.foreign_emit():
        found += foreign.receipt(
            pkg, resolve_pkg(pkg, {}, f"{pkg.path} (default)", None, {}))
    if pkg.regmap:
        found += [("XR-REG-001", m)
                  for m in unused_methods(pkg, out / GEN_HW / f"{cap}Regs.bsv")]
    layers = diag.collect_layers(pkg, ws=ws, assembly=assembly)
    rep.problems, rep.notes = route(found, layers)
    if rep.problems:
        return rep

    def _run_task(h: ext.HookSpec, c: ext.HookCtx):
        return tasks.run(c.pkg, h.task, None, (c.out or out) / "hooks" / h.name, pkgs=index)

    ext.REGISTRY.emit(
        "before_test",
        ext.HookCtx(event="before_test", pkg=pkg, pkgs=index, out=out),
        enabled=hooks_enabled, task_runner=_run_task, ws=ws)

    pts = points(pkg)
    if point:
        pts = [x for x in pts if x[0] == point]
        if not pts:
            raise Bad(f"矩阵里没有叫 {point} 的点")
    rep.points = len(pts)

    seen: dict[tuple, str] = {}
    tbseen: dict[str, str] = {}
    for lbl, ov, hand in pts:
        try:
            vals = resolve_pkg(pkg, {}, f"{pkg.path} (default)", None, ov)
        except Bad as ex:
            # 派生出来的点撞上约束是意料之中；手写的点撞上就是人写错了
            if hand:
                raise
            rep.rows.append(Row(lbl, Mark.skip, f"约束不允许：{ex}"))
            continue
        key = tuple(sorted((k, repr(v.value)) for k, v in vals.items()))
        if key in seen:
            rep.rows.append(Row(lbl, Mark.same, f"解析下来与 {seen[key]} 是同一点"))
            continue
        seen[key] = lbl

        knobs = {k: v.value for k, v in vals.items()}
        notes: list[str] = []
        bad = False
        # 报出每一点实际跑了什么：只打一个勾看不出是核过了还是什么都没跑
        did: list[str] = []

        if has_bsv:
            did.append("调度")
            f = out / GEN_HW / f"{cap}Bare{lbl}.bsv"
            f.write_text(neutral(pkg, vals, lbl), encoding="utf-8")
            nums = [str(vals[k].value) for k, d in pkg.knobs().items()
                    if d["kind"] == "param"]
            top = f"mk{cap}Bare{lbl}_{'_'.join(nums) if nums else '0'}"
            path = ":".join([str(out / GEN_HW), *src]) + ":+"
            ok, hits, log = schedule(top, f, path, work)
            if not ok:
                bad = True
                notes.append("调度：" + (",".join(hits) if hits
                                         else first_err(log)))

        if pkg.regmap:
            did.append("寄存器")
            txt = regs_tb(pkg, vals, lbl)
            if txt:
                f = out / GEN_HW / f"{cap}RegsTb{lbl}.bsv"
                f.write_text(txt, encoding="utf-8")
                path = ":".join([str(out / GEN_HW), *src]) + ":+"
                ok, o = sim(f"mk{cap}RegsTb{lbl}", f, path, work)
                if not ok:
                    bad = True
                    notes.append("寄存器：" + tail(o))

        if tb_gens(pkg) and self_tb:
            d = out / GEN_TEST / lbl
            if err := run_gens(pkg, d, lbl, knobs):
                bad = True
                notes.append(err)
            else:
                dg = digest(d)
                if dg in tbseen:
                    notes.append(f"行为测试与 {tbseen[dg]} 逐字节相同，不重跑")
                else:
                    tbseen[dg] = lbl
                    path = ":".join([str(out / GEN_HW), str(d), *src]) + ":+"
                    tbs = sorted(d.glob("*Tb.bsv"))
                    did.append(f"行为测试 {len(tbs)} 个")
                    for f in tbs:
                        ok, o = sim(f"mk{f.stem}", f, path, work)
                        if not ok:
                            bad = True
                            notes.append(f"{f.stem}：" + tail(o))

        # 黑盒：先证明这一组参数展开得开——参数之间有依赖，某些组合上游本来就不支持
        if pkg.foreign_emit():
            did.append("展开")
            for err in foreign.elaborates(pkg, vals):
                bad = True
                notes.append("展开：" + err)

        # 再跑上游自己的测试，参数按这一点的取值覆盖进去
        if ups := pkg.upstream_tests():
            for u in ups:
                if u.get("default_only") and lbl != "Default":
                    notes.append(f"上游 {u['name']}：仅在默认配置运行")
                    continue
                # 上游的固件常常只对某几档有效：SERV 的 hello_uart.hex 是按 W=1
                # 的时序编的，W=4 时串口波特率对不上，打出来是乱码。跳过要写出来，
                # 不能让它在别的档上假装过了
                if not match_when(u.get("when"), knobs):
                    notes.append(f"上游 {u['name']}：这一档不适用（要 "
                                 + " ".join(f"{k}={v}" for k, v in u["when"].items()) + "）")
                    continue
                did.append(f"上游 {u['name']}")
                if u.get("task"):
                    try:
                        tasks.run(pkg, u["task"], vals, work / "up" / f"{u['name']}{lbl}",
                                  secs=u.get("timeout"), pkgs=index)
                    except Bad as ex:
                        bad = True
                        notes.append(f"上游 {u['name']}：{ex}")
                    continue
                if u.get("params") or u.get("fixed"):
                    want = {p: knobs[k] for p, k in (u.get("params") or {}).items()
                            if k in knobs}
                    want = {p: (int(v) if isinstance(v, bool) else v)
                            for p, v in want.items()}
                    want.update(u.get("fixed") or {})
                else:
                    want = foreign.bake(pkg, vals)
                ok, o = iv.run([pkg.root / f for f in u["files"]], u["dut"],
                               want, work / "up", f"{u['name']}{lbl}",
                               cwd=pkg.root, plusargs=u.get("plusargs") or (),
                               expect=u.get("expect", ""),
                               secs=int(u.get("timeout", 300)))
                if not ok:
                    bad = True
                    notes.append(f"上游 {u['name']}：" + tail(o))

        if not did:
            # 什么都没跑却报绿，比报红还糟——那是在骗人
            notes.append("这个包既没有实现也没有寄存器图，没有可跑的检查")
        ks = " ".join(f"{k}={v}" for k, v in sorted(knobs.items()))
        rep.rows.append(Row(lbl, Mark.bad if bad else Mark.ok,
                            "；".join(notes) if notes else
                            " · ".join(x for x in (ks, "跑了" + "、".join(did) if did else "") if x)))
    ext.REGISTRY.emit(
        "after_test",
        ext.HookCtx(event="after_test", pkg=pkg, pkgs=index, out=out,
                    extra={"failed": rep.failed, "ran": rep.ran}),
        enabled=hooks_enabled, task_runner=_run_task, ws=ws)
    return rep
