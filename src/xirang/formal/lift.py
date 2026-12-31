"""Lift 11-HDL Yosys RTLIL JSON netlists into typed TickIR (XR-FORMAL-001 / XR-FORMAL-002)."""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import tempfile
from typing import Any

from xirang.core.tick import Expr, Signal, TickModule


def find_yosys() -> str | None:
    found = shutil.which("yosys")
    if found:
        return found
    cand = pathlib.Path.home() / "tools" / "oss-cad-suite" / "bin" / "yosys"
    return str(cand) if cand.is_file() else None


def _bit_expr(
    bit: Any,
    bit_to_name: dict[int, tuple[str, int, int]],
    undef_counter: list[int],
    undef_inputs: list[Signal],
) -> Expr:
    if isinstance(bit, str):
        if bit == "0":
            return Expr.const(0, 1)
        if bit == "1":
            return Expr.const(1, 1)
        # XR-FORMAL-002: explicit 4-state X/Z -> fresh UndefIn free input
        undef_counter[0] += 1
        name = f"undef_x_{undef_counter[0]}"
        undef_inputs.append(Signal(name=name, width=1, kind="undef_in"))
        return Expr.var(name, 1)
    if bit in bit_to_name:
        sig_name, width, offset = bit_to_name[bit]
        if width == 1:
            return Expr.var(sig_name, 1)
        return Expr.slice(Expr.var(sig_name, width), offset, offset)
    return Expr.const(0, 1)


def _bus_expr(
    bits: list[Any],
    bit_to_name: dict[int, tuple[str, int, int]],
    undef_counter: list[int],
    undef_inputs: list[Signal],
) -> Expr:
    if not bits:
        return Expr.const(0, 1)
    if all(isinstance(b, str) and b in ("0", "1") for b in bits):
        val = 0
        for i, b in enumerate(bits):
            if b == "1":
                val |= 1 << i
        return Expr.const(val, len(bits))
    # Fast path when bus matches one whole signal in LSB..MSB order
    if isinstance(bits[0], int) and bits[0] in bit_to_name:
        sig_name, width, offset = bit_to_name[bits[0]]
        if offset == 0 and width == len(bits) and all(
            isinstance(b, int) and bit_to_name.get(b) == (sig_name, width, idx)
            for idx, b in enumerate(bits)
        ):
            return Expr.var(sig_name, width)
    parts = [_bit_expr(b, bit_to_name, undef_counter, undef_inputs) for b in reversed(bits)]
    return parts[0] if len(parts) == 1 else Expr.concat(*parts)


def lift_rtlil_json(rtlil: dict[str, Any], top: str | None = None) -> TickModule:
    """Convert Yosys `write_json` RTLIL dict into a single TickModule."""
    modules = rtlil.get("modules") or {}
    if not modules:
        raise ValueError("XR-FORMAL-001: RTLIL JSON contains no modules")
    if top is None:
        top = next(iter(modules))
    if top not in modules:
        raise ValueError(f"XR-FORMAL-001: top module '{top}' not found in RTLIL JSON")
    mod = modules[top]

    inputs: list[Signal] = []
    outputs: list[Signal] = []
    states: list[Signal] = []
    undef_inputs: list[Signal] = []
    undef_counter = [0]
    bit_to_name: dict[int, tuple[str, int, int]] = {}
    out_bits_map: dict[str, list[Any]] = {}

    for raw_name, info in sorted((mod.get("ports") or {}).items()):
        bits = info.get("bits") or []
        width = max(1, len(bits))
        direction = info.get("direction", "input")
        if direction == "input":
            inputs.append(Signal(raw_name, width, "input"))
            for idx, b in enumerate(bits):
                if isinstance(b, int):
                    bit_to_name[b] = (raw_name, width, idx)
        elif direction == "output":
            outputs.append(Signal(raw_name, width, "output"))
            out_bits_map[raw_name] = bits

    # Capture internal netnames so combinational cells map cleanly
    for raw_name, info in sorted((mod.get("netnames") or {}).items()):
        if info.get("hide_name"):
            continue
        bits = info.get("bits") or []
        width = max(1, len(bits))
        for idx, b in enumerate(bits):
            if isinstance(b, int) and b not in bit_to_name:
                bit_to_name[b] = (raw_name, width, idx)

    next_state: dict[str, Expr] = {}
    wires: dict[str, Expr] = {}
    cell_outputs: dict[int, tuple[str, int, int]] = {}

    bin_ops = {
        "$add": "add",
        "$sub": "sub",
        "$and": "and",
        "$or": "or",
        "$xor": "xor",
        "$eq": "eq",
        "$ne": "ne",
        "$lt": "ult",
        "$le": "ule",
        "$gt": "ugt",
        "$ge": "uge",
        "$shl": "shl",
        "$shr": "lshr",
    }
    un_ops = {"$not": "not", "$logic_not": "lnot", "$neg": "neg"}

    for cell_name, cell in sorted((mod.get("cells") or {}).items()):
        ctype = cell.get("type", "")
        conns = cell.get("connections") or {}
        if ctype in ("$dff", "$sdff", "$adff", "$dffe", "$sdffe"):
            q_bits = conns.get("Q") or []
            d_bits = conns.get("D") or []
            width = max(1, len(q_bits))
            st_name = f"st_{cell_name.lstrip('$\\')}"
            init_val = 0
            if "SRST_VALUE" in (cell.get("parameters") or {}):
                raw_srst = cell["parameters"]["SRST_VALUE"]
                try:
                    init_val = int(str(raw_srst), 2)
                except ValueError:
                    init_val = 0
            states.append(Signal(st_name, width, "state", init=init_val))
            for idx, b in enumerate(q_bits):
                if isinstance(b, int):
                    bit_to_name[b] = (st_name, width, idx)
            d_expr = _bus_expr(d_bits, bit_to_name, undef_counter, undef_inputs)
            if ctype in ("$sdff", "$sdffe") and "SRST" in conns:
                rst_expr = _bus_expr(conns["SRST"], bit_to_name, undef_counter, undef_inputs)
                en_expr = _bus_expr(conns["EN"], bit_to_name, undef_counter, undef_inputs) if "EN" in conns else None
                base = Expr.ite(en_expr, d_expr, Expr.var(st_name, width)) if en_expr is not None else d_expr
                next_state[st_name] = Expr.ite(rst_expr, Expr.const(init_val, width), base)
            elif ctype == "$dffe" and "EN" in conns:
                en_expr = _bus_expr(conns["EN"], bit_to_name, undef_counter, undef_inputs)
                next_state[st_name] = Expr.ite(en_expr, d_expr, Expr.var(st_name, width))
            else:
                next_state[st_name] = d_expr
        elif ctype in bin_ops and "Y" in conns:
            y_bits = conns["Y"]
            w_name = f"w_{cell_name.lstrip('$\\')}"
            a = _bus_expr(conns.get("A") or [], bit_to_name, undef_counter, undef_inputs)
            b = _bus_expr(conns.get("B") or [], bit_to_name, undef_counter, undef_inputs)
            wires[w_name] = Expr.binary(bin_ops[ctype], a, b, width=max(1, len(y_bits)))
            for idx, qb in enumerate(y_bits):
                if isinstance(qb, int):
                    cell_outputs[qb] = (w_name, max(1, len(y_bits)), idx)
        elif ctype in un_ops and "Y" in conns:
            y_bits = conns["Y"]
            w_name = f"w_{cell_name.lstrip('$\\')}"
            a = _bus_expr(conns.get("A") or [], bit_to_name, undef_counter, undef_inputs)
            wires[w_name] = Expr.unary(un_ops[ctype], a, width=max(1, len(y_bits)))
            for idx, qb in enumerate(y_bits):
                if isinstance(qb, int):
                    cell_outputs[qb] = (w_name, max(1, len(y_bits)), idx)
        elif ctype == "$mux" and "Y" in conns:
            y_bits = conns["Y"]
            w_name = f"w_{cell_name.lstrip('$\\')}"
            s = _bus_expr(conns.get("S") or [], bit_to_name, undef_counter, undef_inputs)
            a = _bus_expr(conns.get("A") or [], bit_to_name, undef_counter, undef_inputs)
            b = _bus_expr(conns.get("B") or [], bit_to_name, undef_counter, undef_inputs)
            wires[w_name] = Expr.ite(s, b, a)
            for idx, qb in enumerate(y_bits):
                if isinstance(qb, int):
                    cell_outputs[qb] = (w_name, max(1, len(y_bits)), idx)

    merged_map = {**bit_to_name, **cell_outputs}
    output_exprs: dict[str, Expr] = {}
    for out_name, bits in out_bits_map.items():
        output_exprs[out_name] = _bus_expr(bits, merged_map, undef_counter, undef_inputs)

    return TickModule(
        name=top,
        inputs=inputs,
        outputs=outputs,
        states=states,
        undef_inputs=undef_inputs,
        wires=wires,
        next_state=next_state,
        output_exprs=output_exprs,
        metadata={
            "source": "yosys-rtlil-json",
            "xr_formal_002_undef_count": len(undef_inputs),
        },
    )


def lift_verilog_to_tickir(
    verilog_path: pathlib.Path,
    top: str | None = None,
) -> TickModule:
    """Run Yosys to emit RTLIL JSON and lift into TickIR."""
    yosys = find_yosys()
    if not yosys:
        raise RuntimeError("yosys not found on PATH or ~/tools/oss-cad-suite/bin")
    with tempfile.TemporaryDirectory(prefix="xr_lift_") as td:
        json_path = pathlib.Path(td) / "rtlil.json"
        top_cmd = f"hierarchy -top {top}" if top else "hierarchy -auto-top"
        script = f"read_verilog -sv {verilog_path}; {top_cmd}; proc; opt_clean; write_json {json_path}"
        proc = subprocess.run(
            [yosys, "-q", "-p", script],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"yosys lift failed: {proc.stderr.strip() or proc.stdout.strip()}")
        rtlil = json.loads(json_path.read_text(encoding="utf-8"))
    return lift_rtlil_json(rtlil, top=top)
