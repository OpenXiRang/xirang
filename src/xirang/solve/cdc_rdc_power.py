"""Two-stage CDC/SCHED quotient solver (T2), XR-PWR-001 (T3), and XR-PAD-001 SSO gate."""
from __future__ import annotations

from dataclasses import dataclass

from xirang.core.ams_model import ClockDomainIR, PadSlotIR, PowerDomainIR


@dataclass(frozen=True, slots=True)
class GraphEdge:
    src: str
    dst: str
    comb_through: bool


def solve_cdc_then_sched(
    node_clk: dict[str, str],
    edges: list[GraphEdge],
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Execute XR-CDC-001 before XR-SCHED-003 so async edges never get redundant cuts."""
    async_bridges: list[tuple[str, str]] = []
    sync_edges: list[GraphEdge] = []
    for e in edges:
        if node_clk[e.src] != node_clk[e.dst]:
            async_bridges.append((e.src, e.dst))
            # Async Gray FIFO breaks combinational penetration: sigma'(e) = False
        else:
            sync_edges.append(e)

    # Find combinational cycles only on remaining synchronous edges
    cuts: list[tuple[str, str]] = []
    comb_adj: dict[str, list[str]] = {}
    for e in sync_edges:
        if e.comb_through:
            comb_adj.setdefault(e.src, []).append(e.dst)
    visited: set[str] = set()
    active: set[str] = set()

    def dfs(u: str) -> None:
        visited.add(u)
        active.add(u)
        for v in comb_adj.get(u, ()):
            if v in active:
                cuts.append((u, v))
            elif v not in visited:
                dfs(v)
        active.remove(u)

    for n in sorted(comb_adj):
        if n not in visited:
            dfs(n)
    return (async_bridges, cuts)


def check_power_isolation(domains: list[PowerDomainIR], crossings: list[tuple[str, str, bool, bool]]) -> list[str]:
    """XR-PWR-001: check isolation clamps on switchable->AON and level shifters across voltages."""
    by_name = {d.name: d for d in domains}
    errs: list[str] = []
    for src, dst, has_iso, has_ls in crossings:
        ds, dd = by_name[src], by_name[dst]
        if ds.switchable and not dd.switchable and not has_iso:
            errs.append(f"XR-PWR-001: missing isolation clamp on {src}->{dst}")
        if ds.vdd_mv != dd.vdd_mv and not has_ls:
            errs.append(f"XR-PWR-001: missing level shifter on {src}({ds.vdd_mv}mV)->{dst}({dd.vdd_mv}mV)")
    return errs


def check_padring_sso(pads: list[PadSlotIR], min_ratio: float = 0.125) -> list[str]:
    """XR-PAD-001: ensure every IO bank has enough VDD/VSS return pads for switching outputs."""
    errs: list[str] = []
    banks: dict[str, list[PadSlotIR]] = {}
    for p in pads:
        banks.setdefault(p.domain, []).append(p)
    for dom, bp in sorted(banks.items()):
        outs = sum(1 for p in bp if p.direction in {"output", "bidir"})
        if outs == 0:
            continue
        vdd = sum(1 for p in bp if p.direction == "power")
        vss = sum(1 for p in bp if p.direction == "ground")
        if vdd / outs < min_ratio:
            errs.append(f"XR-PAD-001: bank {dom} VDD/out={vdd}/{outs} < {min_ratio}")
        if vss / outs < min_ratio:
            errs.append(f"XR-PAD-001: bank {dom} VSS/out={vss}/{outs} < {min_ratio}")
    return errs


def validate_clock_tree(clocks: list[ClockDomainIR]) -> list[str]:
    names = {c.name for c in clocks}
    errs: list[str] = []
    for c in clocks:
        if c.freq_mhz <= 0:
            errs.append(f"XR-CDC-001: clock {c.name} has non-positive freq {c.freq_mhz}")
        if c.parent is not None and c.parent not in names:
            errs.append(f"XR-CDC-001: clock {c.name} references unknown parent {c.parent}")
    return errs
