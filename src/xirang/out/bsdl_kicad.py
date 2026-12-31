"""Co-projector from solved Padring to IEEE 1149.1 BSDL, ballmap CSV, and KiCad v8 symbol."""
from __future__ import annotations

from xirang.core.ams_model import PadSlotIR, SolvedSnapshot


def emit_bsdl(snap: SolvedSnapshot, idcode_bin: str = "00010000000000000001000000000001") -> str:
    io_pads = [p for p in snap.pads if p.direction in {"input", "output", "bidir"}]
    ports = ",\n    ".join(f"{p.name}: {'in' if p.direction=='input' else ('out' if p.direction=='output' else 'inout')} bit" for p in io_pads)
    return (
        f"entity {snap.chip} is\n  port (\n    {ports}\n  );\n"
        f"  attribute INSTRUCTION_LENGTH of {snap.chip}: entity is 5;\n"
        f"  attribute BOUNDARY_LENGTH of {snap.chip}: entity is {max(1, len(io_pads))};\n"
        f"  attribute IDCODE_REGISTER of {snap.chip}: entity is \"{idcode_bin}\";\n"
        f"end {snap.chip};\n"
    )


def emit_ballmap_csv(snap: SolvedSnapshot) -> str:
    rows = ["pad_no,ball,name,side,direction,domain,drive_ma"]
    for i, p in enumerate(snap.pads, start=1):
        row_ch = chr(ord("A") + ((i - 1) // 16))
        col_no = ((i - 1) % 16) + 1
        rows.append(f"{i},{row_ch}{col_no},{p.name},{p.side},{p.direction},{p.domain},{p.drive_ma}")
    return "\n".join(rows) + "\n"


def _kicad_pin_type(p: PadSlotIR) -> str:
    return {"input": "input", "output": "output", "bidir": "bidirectional", "power": "power_in", "ground": "power_in"}.get(p.direction, "passive")


def emit_kicad_sym(snap: SolvedSnapshot) -> str:
    power = [p for p in snap.pads if p.direction in {"power", "ground"}]
    ctrl = [p for p in snap.pads if p.direction not in {"power", "ground"} and any(k in p.name.lower() for k in ("clk", "rst", "tck", "tms", "tdi", "tdo"))]
    io = [p for p in snap.pads if p not in power and p not in ctrl]
    units = [("1", "Power_and_Decoupling", power), ("2", "Clocks_Reset_JTAG", ctrl), ("3", "GPIO_and_IO", io)]
    lines = [
        "(kicad_symbol_lib (version 20231120) (generator xirang-out)",
        f'  (symbol "{snap.chip}" (pin_names (offset 1.016)) (in_bom yes) (on_board yes)',
    ]
    num = 1
    for uid, uname, plist in units:
        lines.append(f'    (symbol "{snap.chip}_{uid}_1" ; {uname}')
        for idx, p in enumerate(plist):
            y = -idx * 2.54
            lines.append(f'      (pin {_kicad_pin_type(p)} line (at -12.7 {y:.2f} 0) (length 2.54) (name "{p.name}") (number "{num}"))')
            num += 1
        lines.append("    )")
    lines.append("  )")
    lines.append(")")
    return "\n".join(lines) + "\n"
