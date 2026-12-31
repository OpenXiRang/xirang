"""Diplomacy 双边系统求解与 SHA-256 只读配置快照生成（XIR-Solved）。"""
from collections.abc import Mapping
import dataclasses
import hashlib
import json

from xirang.core import diag, ext
from xirang.core.model import Resolved

from .capability import check_capabilities
from .noc import verify_vc_stratification
from .sched import analyze_from_resolved


@dataclasses.dataclass(frozen=True)
class SolvedSnapshot:
    top: str
    target: str
    bus: str
    instances: tuple[dict, ...]
    cuts: tuple[tuple[str, str], ...]
    diagnostics: tuple[dict, ...]
    digest: str
    checks: dict[str, str] = dataclasses.field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not any(d.get("level") == "error" for d in self.diagnostics)

    def to_dict(self) -> dict:
        return {
            "schema": "xir-solved/2",
            "top": self.top,
            "target": self.target,
            "bus": self.bus,
            "instances": list(self.instances),
            "cuts": [list(c) for c in self.cuts],
            "checks": dict(self.checks),
            "diagnostics": list(self.diagnostics),
            "digest": self.digest,
        }


def _check_segments_links(top_pkg) -> list[dict]:
    if top_pkg is None:
        return []
    findings: list[dict] = []
    segs = top_pkg.ip.get("segments") or {}
    links = top_pkg.ip.get("links") or []
    top_layers = diag.collect_layers(top_pkg)
    for idx, lnk in enumerate(links):
        if not isinstance(lnk, Mapping):
            continue
        f_seg, t_seg = lnk.get("from"), lnk.get("to")
        a, b = segs.get(f_seg), segs.get(t_seg)
        if not isinstance(a, Mapping) or not isinstance(b, Mapping):
            continue
        allow = set(lnk.get("allow") or ())
        if a.get("bus") and b.get("bus") and a["bus"] != b["bus"] and not lnk.get("bridge"):
            findings.append({
                "code": "XR-CONV-001",
                "level": "info" if "XR-CONV-001" in allow else "error",
                "pkg": top_pkg.name,
                "message": f"links[{idx}] ({f_seg}->{t_seg}) 跨协议 {a['bus']}!={b['bus']} 未声明 bridge",
            })
        if a.get("dw") and b.get("dw") and a["dw"] != b["dw"] and not lnk.get("width"):
            lv = diag.resolve("XR-CONV-001", [*top_layers, ("link", {c: "info" for c in allow})])[0]
            findings.append({
                "code": "XR-CONV-002",
                "level": "info" if ("XR-CONV-002" in allow or not diag.blocks(lv)) else "error",
                "pkg": top_pkg.name,
                "message": f"links[{idx}] ({f_seg}->{t_seg}) 位宽 {a['dw']}!={b['dw']} 未声明 width",
            })
        if a.get("clock") and b.get("clock") and a["clock"] != b["clock"] and not lnk.get("cdc"):
            findings.append({
                "code": "XR-CDC-001",
                "level": "info" if "XR-CDC-001" in allow else "error",
                "pkg": top_pkg.name,
                "message": f"links[{idx}] ({f_seg}->{t_seg}) 跨时钟域 {a['clock']}!={b['clock']} 未声明 cdc",
            })
    return findings


def solve_system(res: Resolved, pkgs: Mapping, *, target: str | None = None) -> SolvedSnapshot:
    """运行能力匹配、XR-SCHED-003 切点求解、XR-NOC-001 与段间协商，产出生效不可变快照。"""
    ext.REGISTRY.discover_targets(pkgs)
    top_pkg = pkgs.get(res.top)
    eff_target = target or (top_pkg.ip.get("target") if top_pkg else None) or "simbehav"
    diags: list[dict] = []
    cap_diags = check_capabilities(res, pkgs, target=eff_target)
    diags.extend(cap_diags)
    sched_rep = analyze_from_resolved(res, pkgs)
    diags.extend(sched_rep.diagnostics)

    noc_declared = False
    noc_diags: list[dict] = []
    if top_pkg and isinstance(top_pkg.ip.get("noc"), Mapping) and top_pkg.ip["noc"]:
        noc_declared = True
        noc_diags.extend(verify_vc_stratification(top_pkg.ip["noc"], ctx_name=top_pkg.name))
    for _, inst in res.walk():
        p = pkgs.get(inst.of)
        if p and isinstance(p.ip.get("noc"), Mapping) and p.ip["noc"]:
            noc_declared = True
            noc_diags.extend(verify_vc_stratification(p.ip["noc"], ctx_name=inst.name))
    diags.extend(noc_diags)

    seg_diags = _check_segments_links(top_pkg)
    diags.extend(seg_diags)

    all_used = [top_pkg] + [pkgs.get(inst.of) for _, inst in res.walk()]
    has_cap_decl = any(
        p is not None and (p.ip.get("requires") or (isinstance(p.ip.get("socket"), Mapping) and p.ip["socket"].get("kind") == "core"))
        for p in all_used
    )
    has_sched_decl = any(p is not None and bool(p.ip.get("sched")) for p in all_used)
    has_seg_decl = bool(top_pkg and (top_pkg.ip.get("segments") or top_pkg.ip.get("links")))

    def _state(declared: bool, items: list[dict]) -> str:
        if any(d.get("level") == "error" for d in items):
            return "FAIL"
        return "PASS" if declared else "NOT_DECLARED"

    checks = {
        "capabilities": _state(has_cap_decl, cap_diags),
        "sched": _state(has_sched_decl, list(sched_rep.diagnostics)),
        "noc": _state(noc_declared, noc_diags),
        "segments": _state(has_seg_decl, seg_diags),
    }

    inst_docs = tuple(
        {
            "name": inst.name,
            "of": inst.of,
            "addr": inst.addr,
            "size": inst.size,
            "bus": inst.bus,
            "space": inst.space,
            "values": {k: v.value for k, v in sorted(inst.values.items())},
        }
        for _, inst in res.walk()
    )
    canonical = json.dumps(
        {
            "top": res.top,
            "target": eff_target,
            "bus": res.bus,
            "instances": inst_docs,
            "cuts": [list(c) for c in sched_rep.cuts],
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    digest = "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]
    return SolvedSnapshot(
        top=res.top,
        target=eff_target,
        bus=res.bus,
        instances=inst_docs,
        cuts=sched_rep.cuts,
        diagnostics=tuple(diags),
        digest=digest,
        checks=checks,
    )
