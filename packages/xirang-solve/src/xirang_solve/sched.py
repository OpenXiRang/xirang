"""XR-SCHED-003 静态组合依赖签名与最小切点定理。

对每个实例端口建立有向信号依赖图，识别会引发 G0021 的跨组件组合环，
并计算破坏全部环所需的最小寄存切点边集（mkChanCut / mkStreamSkid）。
"""
from collections import defaultdict
from collections.abc import Mapping
import dataclasses


@dataclasses.dataclass(frozen=True)
class PortSigma:
    """两比特端口组合依赖签名与附加逆向依赖。"""

    req_to_rdy: bool = False
    req_to_rsp: bool = False
    rdy_to_req: bool = False
    rsp_to_req: bool = False

    @classmethod
    def from_raw(cls, raw: Mapping | "PortSigma") -> "PortSigma":
        if isinstance(raw, PortSigma):
            return raw
        return cls(
            req_to_rdy=bool(raw.get("req_to_rdy", False)),
            req_to_rsp=bool(raw.get("req_to_rsp", False)),
            rdy_to_req=bool(raw.get("rdy_to_req", False)),
            rsp_to_req=bool(raw.get("rsp_to_req", False)),
        )


@dataclasses.dataclass(frozen=True)
class CombEdge:
    src: str
    dst: str
    kind: str = "link"


@dataclasses.dataclass(frozen=True)
class SchedReport:
    ok: bool
    cycles: tuple[tuple[str, ...], ...]
    cuts: tuple[tuple[str, str], ...]
    diagnostics: tuple[dict, ...]


def _tarjan_scc(adj: dict[str, set[str]]) -> list[list[str]]:
    index = 0
    indices: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    def strongconnect(v: str) -> None:
        nonlocal index
        indices[v] = low[v] = index
        index += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(adj.get(v, ())):
            if w not in indices:
                strongconnect(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], indices[w])
        if low[v] == indices[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1 or (comp[0] in adj.get(comp[0], ())):
                sccs.append(sorted(comp))

    for node in sorted(adj):
        if node not in indices:
            strongconnect(node)
    return sccs


def _normalize_graph(nodes: Mapping, edges: list | tuple) -> tuple[dict[str, set[str]], set[tuple[str, str]]]:
    adj: dict[str, set[str]] = defaultdict(set)
    cuttable: set[tuple[str, str]] = set()

    def add_edge(u: str, v: str, can_cut: bool) -> None:
        adj.setdefault(u, set())
        adj.setdefault(v, set())
        adj[u].add(v)
        if can_cut:
            cuttable.add((u, v))

    for comp, ports in (nodes or {}).items():
        if isinstance(ports, PortSigma):
            ports = {"port": ports}
        elif isinstance(ports, Mapping) and {"req_to_rdy", "req_to_rsp", "rdy_to_req", "rsp_to_req"} & set(ports):
            ports = {"port": ports}
        if not isinstance(ports, Mapping):
            continue
        for pname, sig_raw in ports.items():
            sig = PortSigma.from_raw(sig_raw)
            base = f"{comp}.{pname}"
            if sig.req_to_rdy:
                add_edge(f"{base}.req", f"{base}.rdy", False)
            if sig.req_to_rsp:
                add_edge(f"{base}.req", f"{base}.rsp", False)
            if sig.rdy_to_req:
                add_edge(f"{base}.rdy", f"{base}.req", False)
            if sig.rsp_to_req:
                add_edge(f"{base}.rsp", f"{base}.req", False)

    for e in edges or ():
        if isinstance(e, CombEdge):
            add_edge(e.src, e.dst, e.kind == "link")
        elif isinstance(e, tuple) and len(e) == 2:
            add_edge(str(e[0]), str(e[1]), True)
        elif isinstance(e, Mapping):
            if "src" in e and "dst" in e:
                add_edge(str(e["src"]), str(e["dst"]), e.get("kind", "link") == "link")
            elif "from" in e and "to" in e:
                frm, to = str(e["from"]), str(e["to"])
                add_edge(f"{frm}.req", f"{to}.req", True)
                add_edge(f"{to}.rdy", f"{frm}.rdy", True)
                add_edge(f"{to}.rsp", f"{frm}.rsp", True)

    return adj, cuttable


def _cycle_in_scc(adj: dict[str, set[str]], scc: list[str]) -> list[tuple[str, str]]:
    in_scc = set(scc)
    start = scc[0]
    parent: dict[str, str] = {}
    seen = {start}
    queue = [start]
    while queue:
        u = queue.pop(0)
        for v in sorted(adj.get(u, ())):
            if v not in in_scc:
                continue
            if v == start:
                path = [(u, start)]
                cur = u
                while cur != start:
                    prv = parent[cur]
                    path.append((prv, cur))
                    cur = prv
                return list(reversed(path))
            if v not in seen:
                seen.add(v)
                parent[v] = u
                queue.append(v)
    return [(start, start)]


def analyze_comb_loops(nodes: Mapping, edges: list | tuple) -> SchedReport:
    """分析组合环并求取最小切点集合（mkChanCut / mkStreamSkid）。"""
    adj, cuttable = _normalize_graph(nodes, edges)
    initial_sccs = _tarjan_scc(adj)
    if not initial_sccs:
        return SchedReport(ok=True, cycles=(), cuts=(), diagnostics=())

    working = {u: set(vs) for u, vs in adj.items()}
    cuts: list[tuple[str, str]] = []
    while True:
        sccs = _tarjan_scc(working)
        if not sccs:
            break
        in_scc = set(sccs[0])
        cyc = _cycle_in_scc(working, sccs[0])
        pick = next(((u, v) for u, v in cyc if (u, v) in cuttable), None)
        if pick is None:
            pick = next(
                ((u, v) for u in sorted(in_scc) for v in sorted(working[u]) if v in in_scc),
                cyc[0],
            )
        cuts.append(pick)
        working[pick[0]].discard(pick[1])

    diags = tuple(
        {
            "code": "XR-SCHED-003",
            "level": "error",
            "cycle": list(cyc),
            "cut_points": [list(c) for c in cuts],
            "message": f"检测到跨组件组合依赖环 {cyc}，建议插入 mkChanCut 切点 {cuts}",
        }
        for cyc in initial_sccs
    )
    return SchedReport(
        ok=False,
        cycles=tuple(tuple(c) for c in initial_sccs),
        cuts=tuple(cuts),
        diagnostics=diags,
    )


def analyze_from_resolved(res, pkgs: Mapping) -> SchedReport:
    """从 Resolved 实例树与清单提取 sigma 签名和互连边执行 XR-SCHED-003 检查。"""
    nodes: dict[str, dict] = {}
    for _, inst in res.walk():
        pkg = pkgs.get(inst.of)
        if pkg is None:
            continue
        sc = (pkg.ip.get("sched") or {}).get("sigma") or (pkg.ip.get("sched") or {})
        if isinstance(sc, Mapping) and sc:
            nodes[inst.name] = sc
    top = pkgs.get(res.top)
    edges: list[dict] = []
    if top is not None:
        top_sc = (top.ip.get("sched") or {})
        if isinstance(top_sc.get("edges"), list):
            edges.extend(top_sc["edges"])
        for c in (top.ip.get("connect") or []) + (top.ip.get("links") or []):
            if isinstance(c, Mapping) and "from" in c and "to" in c:
                edges.append(dict(c))
    return analyze_comb_loops(nodes, edges)
