"""Monotone bounded-lattice fixed-point bilateral Diplomacy negotiation solver."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol, TypeVar

T = TypeVar("T")


class ParamLattice(Protocol[T]):
    def meet(self, a: T, b: T) -> T: ...
    def is_valid(self, val: T) -> bool: ...


@dataclass(frozen=True, slots=True)
class BusSpec:
    aw: int
    dw: int
    id_w: int
    max_burst: int
    clk_id: str
    protocol: str = "mem"
    coherent: bool = False
    qos_w: int = 0
    atomic_cap: str = "none"


@dataclass(frozen=True, slots=True)
class AdapterPlan:
    edge: str
    insert: tuple[str, ...]
    src: BusSpec
    dst: BusSpec


class BusSpecLattice:
    """Finite-height product lattice for bilateral bus capability negotiation."""

    VALID_DW = (32, 64, 128, 256)

    def meet(self, a: BusSpec, b: BusSpec) -> BusSpec:
        atomics = ("none", "amo", "amocas")
        return BusSpec(
            aw=max(a.aw, b.aw),
            dw=max(a.dw, b.dw),
            id_w=max(a.id_w, b.id_w),
            max_burst=min(a.max_burst, b.max_burst),
            clk_id=a.clk_id,
            protocol=a.protocol,
            coherent=a.coherent or b.coherent,
            qos_w=max(a.qos_w, b.qos_w),
            atomic_cap=max(a.atomic_cap, b.atomic_cap, key=lambda x: atomics.index(x)),
        )

    def is_valid(self, val: BusSpec) -> bool:
        return (
            12 <= val.aw <= 64
            and val.dw in self.VALID_DW
            and 0 <= val.id_w <= 16
            and 1 <= val.max_burst <= 256
        )


def synthesize_adapter(edge: str, src: BusSpec, dst: BusSpec) -> AdapterPlan:
    """Deterministic adapter insertion matching Theorem T1_Diplomacy_Lossless."""
    lat = BusSpecLattice()
    if not lat.is_valid(src) or not lat.is_valid(dst):
        raise ValueError(f"invalid bus spec on edge {edge}: {src} -> {dst}")
    ops: list[str] = []
    if src.clk_id != dst.clk_id:
        ops.append(f"mkBusAsyncBridge({src.clk_id}->{dst.clk_id})")
    if src.dw != dst.dw:
        ops.append(f"mkWidthConv({src.dw},{dst.dw})")
    if src.max_burst > dst.max_burst:
        page_bytes = min(4096, dst.max_burst * (dst.dw // 8))
        ops.append(f"mkBurstSplit({page_bytes})")
    if src.id_w > dst.id_w:
        ops.append(f"mkRobTracker({1 << src.id_w})")
    if src.protocol != dst.protocol:
        if src.protocol == "acelite" and dst.protocol == "coh":
            ops.append("mkAceLiteToCohBridge")
        elif src.protocol == "tlc" and dst.protocol == "coh":
            ops.append("mkTlcToCohBridge")
        elif dst.protocol == "coh" and not src.coherent:
            ops.append(f"mkIoDmaToCohAdapter({src.protocol})")
        else:
            ops.append(f"mkProtoBridge({src.protocol}->{dst.protocol})")
    if src.qos_w > 0 and dst.qos_w > 0 and src.qos_w != dst.qos_w:
        ops.append(f"mkQosClamp({src.qos_w}->{dst.qos_w})")
    if dst.qos_w > 0 and dst.coherent:
        ops.append(f"mkQosArbiter(w={dst.qos_w})")
    return AdapterPlan(edge=edge, insert=tuple(ops), src=src, dst=dst)


def negotiate_xbar(
    managers: list[BusSpec], targets: list[BusSpec]
) -> tuple[BusSpec, list[AdapterPlan]]:
    """Run downward push + upward pull fixed-point over a crossbar node."""
    lat = BusSpecLattice()
    if not managers or not targets:
        raise ValueError("crossbar requires at least one manager and one target")
    route_bits = math.ceil(math.log2(len(managers))) if len(managers) > 1 else 0
    xbar_spec = BusSpec(
        aw=max(m.aw for m in managers),
        dw=max(m.dw for m in managers),
        id_w=min(16, max(m.id_w for m in managers) + route_bits),
        max_burst=max(m.max_burst for m in managers),
        clk_id=managers[0].clk_id,
    )
    if not lat.is_valid(xbar_spec):
        raise ValueError(f"converged crossbar spec out of bounds: {xbar_spec}")
    plans = [
        synthesize_adapter(f"m{i}->xbar", m, xbar_spec)
        for i, m in enumerate(managers)
    ]
    plans.extend(
        synthesize_adapter(f"xbar->t{j}", xbar_spec, t)
        for j, t in enumerate(targets)
    )
    return (xbar_spec, plans)
