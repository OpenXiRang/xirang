"""Level-3 orchestration wiring Diplomacy coherent fabric synthesis into BSV assembly."""
from __future__ import annotations

import pathlib

from xirang.core.manifest import Pkg
from xirang.core.resolve import Resolved
from xirang.gen.assemble import assemble_bundle
from xirang.solve.coherent_fabric import emit_fabric_bsv, negotiate_coherent_fabric
from xirang.solve.diplomacy_fp import BusSpec


def _walk_leafs(instances):
    for inst in instances:
        if inst.children:
            yield from _walk_leafs(inst.children)
        else:
            yield inst


def assemble_coherent_bundle(
    res: Resolved,
    pkgs: dict[str, Pkg],
    top_module: str,
    *,
    foreign_ports: dict[str, dict] | None = None,
) -> tuple[str, dict[str, str], list[pathlib.Path]]:
    """Assemble a SoC and emit a synthesized coherent L2 fabric when coh_hub + coherent cores are present."""
    ctrl = (pkgs[res.top].ip.get("contract") or {}).get("ctrl") or {}
    aw, dw = int(ctrl.get("aw", 32)), int(ctrl.get("dw", 32))
    coh_leafs = []
    dma_leafs = []
    has_coh_hub = False
    for inst in _walk_leafs(res.instances):
        p = pkgs[inst.of]
        sock = p.ip.get("socket") or {}
        if inst.of in ("cohdir", "coh_hub") or sock.get("kind") == "coh_hub":
            has_coh_hub = True
        elif sock.get("coherent") is True:
            coh_leafs.append((inst, p))
        elif sock.get("dma") is True:
            dma_leafs.append((inst, p))

    extra_fabric: dict[str, str] | None = None
    fabric_note: str | None = None
    if has_coh_hub and coh_leafs:
        coh_specs = [
            BusSpec(
                aw=int(((p.ip.get("contract") or {}).get("ctrl") or {}).get("aw", aw)),
                dw=max(64, int(((p.ip.get("contract") or {}).get("ctrl") or {}).get("dw", dw))),
                id_w=4, max_burst=8, clk_id="core_clk", protocol="coh",
                coherent=True, qos_w=4, atomic_cap="amocas",
            )
            for _, p in coh_leafs
        ]
        dma_specs = [
            BusSpec(
                aw=aw, dw=max(64, dw), id_w=4, max_burst=8, clk_id="io_clk",
                protocol="acelite", coherent=False, qos_w=4, atomic_cap="none",
            )
            for _, _ in dma_leafs
        ]
        l2_spec = BusSpec(
            aw=aw, dw=max(64, dw), id_w=4, max_burst=8, clk_id="core_clk",
            protocol="coh", coherent=True, qos_w=4, atomic_cap="amocas",
        )
        mem_spec = BusSpec(
            aw=aw, dw=max(64, dw), id_w=6, max_burst=8, clk_id="ddr_clk",
            protocol="axi4", coherent=False, qos_w=4, atomic_cap="amocas",
        )
        mmio_spec = BusSpec(
            aw=aw, dw=dw, id_w=0, max_burst=1, clk_id="pclk",
            protocol="apb4" if res.bus == "apb4" else "reg", coherent=False,
        )
        plan = negotiate_coherent_fabric(coh_specs, dma_specs, l2_spec, [mmio_spec], [mem_spec])
        extra_fabric = {f"{top_module}CohFabric.bsv": emit_fabric_bsv(f"{top_module}CohFabric", plan)}
        fabric_note = f"Coherent fabric synthesized: {top_module}CohFabric.bsv ({plan.hub_masters} masters, atomic={plan.atomic_cap})"

    return assemble_bundle(
        res, pkgs, top_module,
        foreign_ports=foreign_ports,
        extra_fabric=extra_fabric,
        fabric_note=fabric_note,
    )
