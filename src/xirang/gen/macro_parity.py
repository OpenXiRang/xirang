"""XR-TECH-003 port parity across RTL (.v), Liberty (.lib), LEF (.lef), SPICE (.sp), and optional Touchstone (.s2p/.s4p)."""
from __future__ import annotations

import math
import re


def parse_verilog_ports(text: str) -> set[str]:
    m = re.search(r"\bmodule\s+\w+\s*\((.*?)\)\s*;", text, re.S)
    if not m:
        return set()
    ports: set[str] = set()
    for tok in m.group(1).split(","):
        tok = tok.strip()
        if not tok:
            continue
        name = re.split(r"\s+", tok)[-1].strip()
        if name:
            ports.add(name)
    return ports


def parse_liberty_pins(text: str) -> set[str]:
    return set(re.findall(r'\b(?:pg_pin|pin)\s*\(\s*"?([A-Za-z_][A-Za-z0-9_]*)"?\s*\)', text))


def parse_lef_pins(text: str) -> set[str]:
    return set(re.findall(r"^\s*PIN\s+([A-Za-z_][A-Za-z0-9_]*)\s*$", text, re.M))


def parse_spice_ports(text: str) -> set[str]:
    m = re.search(r"^\s*\.subckt\s+\S+\s+(.+)$", text, re.I | re.M)
    if not m:
        return set()
    return {t.strip() for t in m.group(1).split() if t.strip()}


def parse_touchstone_ports(text: str) -> int:
    """Infer port count (2 or 4) from first data row of a Touchstone v1.1 file."""
    data_nums: list[float] = []
    saw_opt = False
    for raw in text.splitlines():
        line = raw.split("!", 1)[0].strip()
        if not line:
            continue
        if line.startswith("#"):
            saw_opt = True
            continue
        if not saw_opt:
            continue
        toks = line.split()
        try:
            vals = [float(t) for t in toks]
        except ValueError:
            return 0
        data_nums.extend(vals)
        if len(data_nums) == 9:
            return 2
        if len(data_nums) == 33:
            return 4
        if len(data_nums) > 33:
            return 0
    return 0


def check_touchstone_s2p(text: str) -> list[str]:
    """Validate Touchstone v1.1 option line, monotonic frequency grid, and finite S-matrix columns."""
    errs: list[str] = []
    opt_line: str | None = None
    rows: list[list[float]] = []
    for raw in text.splitlines():
        line = raw.split("!", 1)[0].strip()
        if not line:
            continue
        if line.startswith("#"):
            if opt_line is None:
                opt_line = line
            continue
        if opt_line is None:
            errs.append("XR-TECH-003 touchstone missing '#' option line before data")
            return errs
        try:
            rows.append([float(t) for t in line.split()])
        except ValueError as exc:
            errs.append(f"XR-TECH-003 touchstone non-numeric token: {exc}")
            return errs

    if opt_line is None:
        return ["XR-TECH-003 touchstone missing '#' option line"]
    if not re.match(r"^#\s+(Hz|kHz|MHz|GHz)\s+S\s+(RI|MA|DB)\s+R\s+[0-9]+(?:\.[0-9]+)?$", opt_line, re.I):
        errs.append(f"XR-TECH-003 touchstone malformed option line: {opt_line!r}")

    if not rows:
        errs.append("XR-TECH-003 touchstone contains no frequency rows")
        return errs

    ncols = len(rows[0])
    if ncols not in (9, 33):
        errs.append(f"XR-TECH-003 touchstone unsupported column count {ncols} (expected 9 for .s2p or 33 for .s4p)")
        return errs

    prev_f = -math.inf
    for idx, r in enumerate(rows):
        if len(r) != ncols:
            errs.append(f"XR-TECH-003 touchstone row {idx} has {len(r)} columns (expected {ncols})")
            break
        if any(not math.isfinite(v) for v in r):
            errs.append(f"XR-TECH-003 touchstone row {idx} contains non-finite value")
            break
        if r[0] <= prev_f:
            errs.append(f"XR-TECH-003 touchstone frequencies not strictly monotonic at row {idx}: {r[0]} <= {prev_f}")
            break
        prev_f = r[0]
    return errs


def check_macro_parity(
    rtl_v: str,
    lib_txt: str,
    lef_txt: str,
    spice_txt: str,
    pg_pins: set[str] | None = None,
    sparams_txt: str | None = None,
) -> list[str]:
    """Verify XR-TECH-003 4-way port parity (plus optional 7th Touchstone S-parameter view check)."""
    pg = pg_pins or {"VDD", "VSS"}
    v_ports = parse_verilog_ports(rtl_v)
    expected_phys = v_ports | pg
    l_ports = parse_liberty_pins(lib_txt)
    f_ports = parse_lef_pins(lef_txt)
    s_ports = parse_spice_ports(spice_txt)
    errs: list[str] = []
    for view, got in (("liberty", l_ports), ("lef", f_ports), ("spice", s_ports)):
        if got != expected_phys:
            miss = sorted(expected_phys - got)
            extra = sorted(got - expected_phys)
            errs.append(f"XR-TECH-003 {view} mismatch: missing={miss} extra={extra}")
    if sparams_txt is not None:
        errs.extend(check_touchstone_s2p(sparams_txt))
    return errs
