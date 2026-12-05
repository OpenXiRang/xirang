"""构建计划：把一次 build 要跑的步骤、输入、输出与 Hook 结构化，支持 `--plan` 干跑。"""
import dataclasses
import json
import pathlib

from xirang_core import ext
from xirang_core.manifest import GEN_HW, GEN_SW, Pkg
from xirang_core.model import Resolved
from xirang_core.when import match_when


@dataclasses.dataclass(frozen=True)
class BuildStep:
    id: str
    stage: str
    kind: str
    desc: str
    inputs: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    command: str | None = None
    hook: bool = False


@dataclasses.dataclass(frozen=True)
class BuildPlan:
    top: str
    out: str
    steps: tuple[BuildStep, ...]


def _knobs(res: Resolved) -> dict[str, object]:
    out: dict[str, object] = {}
    for _, i in res.walk():
        for k, v in i.values.items():
            out[k] = v.value
            out[f"{i.name}.{k}"] = v.value
    return out


def _hook_steps(reg: ext.Registry, event: str, pkg: Pkg | None, ws,
                knobs: dict[str, object], hooks_enabled: bool) -> list[BuildStep]:
    if not hooks_enabled:
        return []
    out: list[BuildStep] = []
    for idx, h in enumerate(reg.hooks_for(event, pkg=pkg, ws=ws)):
        if not match_when(h.when, knobs):
            continue
        cmd = f"task:{h.task}" if h.task else f"plugin:{h.name}"
        out.append(BuildStep(
            id=f"hook.{event}.{idx}",
            stage=event,
            kind="hook",
            desc=h.desc or f"{event} hook {h.name}",
            command=cmd,
            hook=True,
        ))
    return out


def plan_build(res: Resolved, pkgs: dict[str, Pkg], *,
               out: pathlib.Path, bare: bool = False,
               synthesise: bool = True, ws=None,
               hooks_enabled: bool = True,
               reg: ext.Registry | None = None) -> BuildPlan:
    reg = reg or ext.REGISTRY
    top_pkg = pkgs[res.top]
    knobs = _knobs(res)
    steps: list[BuildStep] = []

    steps += _hook_steps(reg, "before_gen", top_pkg, ws, knobs, hooks_enabled)
    cap = res.top[:1].upper() + res.top[1:]
    top_mod = "".join(w.capitalize() for w in res.top.replace("-", "_").split("_"))

    if top_pkg.is_assembly:
        reg_pkgs = sorted({i.of for _, i in res.walk() if i.of in pkgs and pkgs[i.of].regmap})
        if reg_pkgs:
            steps.append(BuildStep(
                id="gen.regmap",
                stage="gen",
                kind="gen",
                desc=f"生成寄存器组与 C 头（{', '.join(reg_pkgs)}）",
                inputs=tuple(f"{n}/regmap.yaml" for n in reg_pkgs),
                outputs=(str(out / GEN_HW), str(out / GEN_SW)),
            ))
        steps.append(BuildStep(
            id="gen.assemble",
            stage="gen",
            kind="gen",
            desc=f"生成装配顶层 {top_mod}Pkg.bsv",
            inputs=(str(top_pkg.root / "ip.yaml"),),
            outputs=(str(out / GEN_HW / f"{top_mod}Pkg.bsv"),
                     str(out / "regmap.json"),
                     str(out / "addr_map.md")),
        ))
    else:
        kind = "Bare" if bare else "Wrap"
        steps.append(BuildStep(
            id="gen.wrap",
            stage="gen",
            kind="gen",
            desc=f"生成{'中立' if bare else '扁平'}顶层 {cap}{kind}.bsv",
            inputs=(str(top_pkg.root / "ip.yaml"),),
            outputs=(str(out / GEN_HW / f"{cap}{kind}.bsv"),),
        ))
        if top_pkg.regmap:
            steps.append(BuildStep(
                id="gen.regmap",
                stage="gen",
                kind="gen",
                desc=f"生成 {res.top} 寄存器组与 C 头",
                inputs=(str(top_pkg.root / "regmap.yaml"),),
                outputs=(str(out / GEN_HW), str(out / GEN_SW)),
            ))

    steps += _hook_steps(reg, "after_gen", top_pkg, ws, knobs, hooks_enabled)
    steps += _hook_steps(reg, "before_build", top_pkg, ws, knobs, hooks_enabled)

    if synthesise:
        steps.append(BuildStep(
            id="build.synth",
            stage="build",
            kind="synth",
            desc=f"调用 bsc / ecc 综合 {res.top}",
            inputs=(str(out / GEN_HW),),
            outputs=(str(out / "rtl"),),
            command=f"synth mk{top_mod}" if top_pkg.is_assembly else f"synth mk{cap}",
        ))

    steps += _hook_steps(reg, "after_build", top_pkg, ws, knobs, hooks_enabled)
    return BuildPlan(top=res.top, out=str(out), steps=tuple(steps))


def format_plan(plan: BuildPlan, *, as_json: bool = False) -> str:
    if as_json:
        return json.dumps({
            "top": plan.top,
            "out": plan.out,
            "steps": [dataclasses.asdict(s) for s in plan.steps],
        }, indent=2, ensure_ascii=False)
    lines = [f"构建计划 {plan.top} -> {plan.out}（{len(plan.steps)} 步）"]
    for n, s in enumerate(plan.steps, 1):
        tag = "[hook]" if s.hook else f"[{s.kind}]"
        extra = f"  ({s.command})" if s.command else ""
        lines.append(f"  {n:>2}. {tag:<7} {s.id:<18} {s.desc}{extra}")
    return "\n".join(lines)
