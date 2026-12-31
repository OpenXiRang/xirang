"""Declarative 4-side padring Verilog, DEF placement, and adapter synthesis helpers."""
from __future__ import annotations

from xirang.core.ams_model import PadSlotIR

PDK_IO_CELLS: dict[str, str] = {
    "pdkics55": "IC055L_GPIO3P3V",
    "pdksky130": "sky130_ef_io__gpiov2_pad_wrapped",
    "pdkihp130": "sg13g2_IOPadInOut30mA",
    "generic": "xr_io_pad_cell",
}


def emit_padring_sv(top: str, pads: list[PadSlotIR], target: str = "generic") -> str:
    cell = PDK_IO_CELLS.get(target, PDK_IO_CELLS["generic"])
    ports: list[str] = []
    body: list[str] = []
    for p in pads:
        if p.direction == "input":
            ports.append(f"  input  wire pad_{p.name}")
        elif p.direction == "output":
            ports.append(f"  output wire pad_{p.name}")
        elif p.direction in {"bidir", "analog"}:
            ports.append(f"  inout  wire pad_{p.name}")
        body.append(f"  // slot {p.side}: {p.name} ({p.direction}, {p.domain}, {p.drive_ma}mA, cell={cell})")
    body.append(f"  // auto-instances: 4x Corner, Filler, PowerCut, SealRing, mkBoundaryScanRing (target={target})")
    return f"module {top}_padring (\n" + ",\n".join(ports) + "\n);\n" + "\n".join(body) + "\nendmodule\n"


def emit_padring_def(
    top: str,
    pads: list[PadSlotIR],
    die_w_um: int = 1000,
    die_h_um: int = 1000,
    target: str = "generic",
) -> str:
    w_dbu = die_w_um * 1000
    h_dbu = die_h_um * 1000
    cell = PDK_IO_CELLS.get(target, PDK_IO_CELLS["generic"])
    by_side: dict[str, list[PadSlotIR]] = {"north": [], "south": [], "east": [], "west": []}
    for p in pads:
        by_side.setdefault(p.side if p.side in by_side else "north", []).append(p)

    lines = [
        "VERSION 5.8 ;",
        f"DESIGN {top}_padring ;",
        "UNITS DISTANCE MICRONS 1000 ;",
        f"DIEAREA ( 0 0 ) ( {w_dbu} {h_dbu} ) ;",
        "COMPONENTS 4 ;",
        f"- corner_sw {cell}_CORNER + PLACED ( 0 0 ) N ;",
        f"- corner_se {cell}_CORNER + PLACED ( {w_dbu} 0 ) W ;",
        f"- corner_ne {cell}_CORNER + PLACED ( {w_dbu} {h_dbu} ) S ;",
        f"- corner_nw {cell}_CORNER + PLACED ( 0 {h_dbu} ) E ;",
        "END COMPONENTS",
        f"PINS {len(pads)} ;",
    ]
    orient_map = {"north": "S", "south": "N", "east": "W", "west": "E"}
    for side in ("north", "south", "east", "west"):
        plist = by_side[side]
        n = max(1, len(plist))
        for idx, p in enumerate(plist):
            frac = (idx + 1) / (n + 1)
            if side == "north":
                x, y = int(w_dbu * frac), h_dbu
            elif side == "south":
                x, y = int(w_dbu * frac), 0
            elif side == "east":
                x, y = w_dbu, int(h_dbu * frac)
            else:
                x, y = 0, int(h_dbu * frac)
            lines.append(f"- {p.name} + NET {p.name} + PLACED ( {x} {y} ) {orient_map[side]} ;")
    lines.append("END PINS")
    lines.append(f"# ring_meta: filler=auto power_cut=auto seal_ring=auto target={target}")
    lines.append("END DESIGN")
    return "\n".join(lines) + "\n"


def emit_adapter_bsv(links: list[dict[str, object]], aw: int = 32, dw: int = 32) -> tuple[list[str], list[str]]:
    """Generate BSV imports and adapter instantiations for solved segment/bridge links."""
    imports: list[str] = []
    decls: list[str] = []
    seen_imp: set[str] = set()

    def add_imp(mod: str) -> None:
        if mod not in seen_imp:
            seen_imp.add(mod)
            imports.append(f"import {mod}::*;")

    for i, lnk in enumerate(links):
        if lnk.get("cdc"):
            add_imp("BusAsyncBridge")
            decls.append(f"  // adapter[{i}] CDC: {lnk.get('from')} -> {lnk.get('to')} (mkBusAsyncBridge#({aw}, {dw}))")
            decls.append(f"  BusAsyncBridgeIfc#({aw}, {dw}) seg_cdc_{i} <- mkBusAsyncBridge(clk, rst_n, clk, rst_n);")
        if lnk.get("bridge") in ("width", "width_conv"):
            w = int(lnk.get("width") or dw)
            add_imp("WidthConv")
            decls.append(f"  WidthConvIfc#({dw}, {max(w, dw * 2)}) seg_wconv_{i} <- mkWidthConv;")
        if lnk.get("bridge") in ("burst", "burst_split"):
            add_imp("BurstSplit")
            decls.append(f"  BurstSplitIfc#({aw}) seg_bsplit_{i} <- mkBurstSplit(16, 4096);")
        if lnk.get("bridge") in ("rob", "rob_tracker"):
            add_imp("RobTracker")
            decls.append(f"  RobTrackerIfc#(8, 4, {dw}) seg_rob_{i} <- mkRobTracker;")
    return imports, decls
