"""Coherent multi-protocol interconnect synthesizer for Diplomacy fixed-point solver."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .diplomacy_fp import AdapterPlan, BusSpec, synthesize_adapter


@dataclass(frozen=True, slots=True)
class CoherentFabricPlan:
    hub_spec: BusSpec
    mmio_spec: BusSpec
    mem_spec: BusSpec
    adapters: tuple[AdapterPlan, ...]
    hub_masters: int
    qos_enabled: bool
    atomic_cap: str


def negotiate_coherent_fabric(
    coh_managers: list[BusSpec],
    io_dma_managers: list[BusSpec],
    l2_spec: BusSpec,
    mmio_targets: list[BusSpec],
    mem_targets: list[BusSpec],
) -> CoherentFabricPlan:
    """Negotiate a zero-glue coherent L2 hub plus IO-DMA and MMIO/DRAM fabric."""
    if not coh_managers:
        raise ValueError("coherent fabric requires at least one coherent manager")
    if not mem_targets:
        raise ValueError("coherent fabric requires at least one backing memory target")

    all_mgrs = list(coh_managers) + list(io_dma_managers)
    route_bits = math.ceil(math.log2(len(all_mgrs))) if len(all_mgrs) > 1 else 0
    atomics = ("none", "amo", "amocas")
    max_atomic = max((m.atomic_cap for m in all_mgrs), key=lambda a: atomics.index(a))
    qos_w = max([l2_spec.qos_w, *(m.qos_w for m in all_mgrs)], default=0)

    hub_spec = BusSpec(
        aw=max(l2_spec.aw, *(m.aw for m in all_mgrs)),
        dw=max(l2_spec.dw, *(m.dw for m in all_mgrs)),
        id_w=min(16, max(l2_spec.id_w, *(m.id_w for m in all_mgrs)) + route_bits),
        max_burst=max(l2_spec.max_burst, *(m.max_burst for m in all_mgrs)),
        clk_id=l2_spec.clk_id,
        protocol="coh",
        coherent=True,
        qos_w=qos_w,
        atomic_cap=max_atomic,
    )
    mem_spec = BusSpec(
        aw=max(hub_spec.aw, *(t.aw for t in mem_targets)),
        dw=max(hub_spec.dw, *(t.dw for t in mem_targets)),
        id_w=hub_spec.id_w,
        max_burst=min(t.max_burst for t in mem_targets),
        clk_id=mem_targets[0].clk_id,
        protocol=mem_targets[0].protocol,
        coherent=False,
        qos_w=qos_w,
        atomic_cap=max_atomic,
    )
    mmio_spec = BusSpec(
        aw=max([32, *(t.aw for t in mmio_targets)]),
        dw=max([32, *(t.dw for t in mmio_targets)]),
        id_w=0,
        max_burst=1,
        clk_id=mmio_targets[0].clk_id if mmio_targets else l2_spec.clk_id,
        protocol=mmio_targets[0].protocol if mmio_targets else "reg",
        coherent=False,
        qos_w=0,
        atomic_cap="none",
    )

    plans: list[AdapterPlan] = []
    for i, m in enumerate(coh_managers):
        plans.append(synthesize_adapter(f"core{i}->coh_hub", m, hub_spec))
    for i, dma in enumerate(io_dma_managers):
        plans.append(synthesize_adapter(f"dma{i}->coh_hub", dma, hub_spec))
    for j, mt in enumerate(mem_targets):
        plans.append(synthesize_adapter(f"coh_hub->mem{j}", hub_spec, mt))
    for j, pt in enumerate(mmio_targets):
        plans.append(synthesize_adapter(f"mmio_xbar->p{j}", mmio_spec, pt))

    return CoherentFabricPlan(
        hub_spec=hub_spec,
        mmio_spec=mmio_spec,
        mem_spec=mem_spec,
        adapters=tuple(plans),
        hub_masters=len(all_mgrs),
        qos_enabled=qos_w > 0,
        atomic_cap=max_atomic,
    )


def emit_fabric_bsv(name: str, plan: CoherentFabricPlan, *, sets: int = 16, ways: int = 4) -> str:
    """Emit synthesizable BSV top-level coherent fabric wiring from a solved plan."""
    h = plan.hub_spec
    lines = [
        f"package {name};",
        "",
        "import Vector::*;",
        "import CohIf::*;",
        "import CohL2Hub::*;",
        "",
        f"// Synthesized by xirang diplomatic solver ({plan.hub_masters} masters, atomic={plan.atomic_cap}, qos={plan.qos_enabled}).",
    ]
    for ap in plan.adapters:
        if ap.insert:
            lines.append(f"// Edge {ap.edge}: {' -> '.join(ap.insert)}")
    lines += [
        f"interface {name}Ifc;",
        f"  interface Vector#({plan.hub_masters}, CohTarget#({h.aw}, {h.dw}, {h.id_w})) masters;",
        f"  interface MemManager#({plan.mem_spec.aw}, {plan.mem_spec.dw}, {plan.mem_spec.id_w}) backingMem;",
        "  (* always_ready *) method Bool swmrOk;",
        "  (* always_ready *) method Bool eccFault;",
        "endinterface",
        "",
        f"module mk{name}({name}Ifc);",
        f"  CohL2HubIfc#({plan.hub_masters}, {sets}, {ways}, {h.aw}, {h.dw}, {h.id_w}) hub <- mkCohL2Hub;",
        "  interface masters = hub.clients;",
        "  interface backingMem = hub.mem;",
        "  method Bool swmrOk = hub.swmrOk;",
        "  method Bool eccFault = hub.eccUncorrectable;",
        "endmodule",
        "",
        "endpackage",
        "",
    ]
    return "\n".join(lines)
