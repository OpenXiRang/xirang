"""XR-NOC-001 片上网络消息类虚通道严格分层与无死锁证明器。"""
from collections.abc import Mapping
import graphlib


def _canon(name: str) -> str:
    return name.strip().lower()


def verify_vc_stratification(noc_spec: Mapping, ctx_name: str = "noc") -> list[dict]:
    """校验非一致至少 2 VC (Req < Resp)、一致 3-5 VC (Req < Probe < Grant < Finish) 及无条件排空。"""
    if not noc_spec:
        return []
    out: list[dict] = []
    coherent = bool(noc_spec.get("coherent", False))
    if noc_spec.get("sink_drain") is not True:
        out.append({
            "code": "XR-NOC-001",
            "level": "error",
            "pkg": ctx_name,
            "message": f"{ctx_name}: 接收端未声明无条件排空响应（sink_drain: true），存在协议级互锁死锁风险",
        })

    raw_vc = noc_spec.get("vc_classes") or {}
    if not isinstance(raw_vc, Mapping) or not raw_vc:
        out.append({
            "code": "XR-NOC-001",
            "level": "error",
            "pkg": ctx_name,
            "message": f"{ctx_name}: noc.vc_classes 缺失消息类到虚通道编号映射",
        })
        return out

    vc: dict[str, int] = {_canon(k): int(v) for k, v in raw_vc.items()}
    if any(v < 0 for v in vc.values()):
        out.append({
            "code": "XR-NOC-001",
            "level": "error",
            "pkg": ctx_name,
            "message": f"{ctx_name}: 虚通道编号必须非负，实际为 {dict(vc)}",
        })

    chain = ("req", "probe", "grant", "finish") if coherent else ("req", "resp")
    min_vcs = 3 if coherent else 2
    if len(set(vc.values())) < min_vcs:
        out.append({
            "code": "XR-NOC-001",
            "level": "error",
            "pkg": ctx_name,
            "message": f"{ctx_name}: {'一致性' if coherent else '非一致'} NoC 至少需要 {min_vcs} 个独立 VC，当前为 {len(set(vc.values()))}",
        })

    missing = [c for c in (("req", "probe", "grant") if coherent else ("req", "resp")) if c not in vc]
    if missing:
        out.append({
            "code": "XR-NOC-001",
            "level": "error",
            "pkg": ctx_name,
            "message": f"{ctx_name}: vc_classes 缺少必需消息类 {missing}",
        })
        return out

    present = [c for c in chain if c in vc]
    for a, b in zip(present, present[1:]):
        if not (vc[a] < vc[b]):
            out.append({
                "code": "XR-NOC-001",
                "level": "error",
                "pkg": ctx_name,
                "message": f"{ctx_name}: 虚通道层级违反严格偏序 {a}({vc[a]}) < {b}({vc[b]})",
            })

    if coherent and "grant" in vc and "resp" in vc and vc["resp"] <= vc["req"]:
        out.append({
            "code": "XR-NOC-001",
            "level": "error",
            "pkg": ctx_name,
            "message": f"{ctx_name}: 响应通道 resp({vc['resp']}) 不得复用到 req({vc['req']}) 或更低虚通道",
        })

    if cdg := noc_spec.get("cdg_edges"):
        graph: dict[str, set[str]] = {}
        for e in cdg:
            if isinstance(e, (list, tuple)) and len(e) == 2:
                graph.setdefault(str(e[0]), set()).add(str(e[1]))
                graph.setdefault(str(e[1]), set())
        try:
            list(graphlib.TopologicalSorter(graph).static_order())
        except graphlib.CycleError as ex:
            out.append({
                "code": "XR-NOC-001",
                "level": "error",
                "pkg": ctx_name,
                "message": f"{ctx_name}: 通道依赖图存在转向环：{ex}",
            })
    return out
