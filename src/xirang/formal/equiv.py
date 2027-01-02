"""Equivalence checking and bidirectional Verilog emission for TickIR (XR-FORMAL-003)."""
from __future__ import annotations

import pathlib
import subprocess
import tempfile
from typing import Any

from xirang.core.tick import Expr, TickModule, topo_ordered_wires

from .lift import find_yosys, lift_verilog_to_tickir


def _v_width_expr(expr_str: str, cur_w: int, tgt_w: int, signed: bool = False) -> str:
    if cur_w == tgt_w:
        return expr_str
    if cur_w > tgt_w:
        return f"({expr_str})[{tgt_w - 1}:0]" if tgt_w > 1 else f"({expr_str})[0]"
    pad = tgt_w - cur_w
    if signed:
        sign_bit = f"({expr_str})[{cur_w - 1}]" if cur_w > 1 else f"({expr_str})"
        return f"{{{{{pad}{{{sign_bit}}}}}, ({expr_str})}}"
    return f"{{{pad}'d0, ({expr_str})}}"


def _v_expr(expr: Expr, var_widths: dict[str, int]) -> str:
    op = expr.op
    w = max(1, expr.width)
    if op == "const":
        val = int(expr.args[0]) & ((1 << w) - 1)
        return f"{w}'d{val}"
    if op == "var":
        name = str(expr.args[0])
        vw = var_widths.get(name, w)
        return _v_width_expr(name, vw, w, signed=False)
    if op == "mem_read":
        mname = str(expr.args[0])
        addr = _v_expr(expr.args[1], var_widths)
        return f"{mname}[{addr}]"
    if op == "zext":
        a: Expr = expr.args[0]
        return _v_width_expr(_v_expr(a, var_widths), a.width, w, signed=False)
    if op == "sext":
        a = expr.args[0]
        return _v_width_expr(_v_expr(a, var_widths), a.width, w, signed=True)
    if op == "not":
        a = expr.args[0]
        ae = _v_width_expr(_v_expr(a, var_widths), a.width, w, signed=False)
        return f"(~({ae}))"
    if op == "lnot":
        a = expr.args[0]
        return _v_width_expr(f"(({_v_expr(a, var_widths)}) == {a.width}'d0 ? 1'b1 : 1'b0)", 1, w)
    if op == "neg":
        a = expr.args[0]
        ae = _v_width_expr(_v_expr(a, var_widths), a.width, w, signed=False)
        return f"(-({ae}))"
    if op == "red_and":
        a = expr.args[0]
        return _v_width_expr(f"(&({_v_expr(a, var_widths)}))", 1, w)
    if op == "red_or":
        a = expr.args[0]
        return _v_width_expr(f"(|({_v_expr(a, var_widths)}))", 1, w)
    if op == "red_xor":
        a = expr.args[0]
        return _v_width_expr(f"(^({_v_expr(a, var_widths)}))", 1, w)
    if op == "ite":
        c, t, f = expr.args
        cs = f"(|({_v_expr(c, var_widths)}))"
        ts = _v_width_expr(_v_expr(t, var_widths), t.width, w)
        fs = _v_width_expr(_v_expr(f, var_widths), f.width, w)
        return f"({cs} ? ({ts}) : ({fs}))"
    if op == "slice":
        a = expr.args[0]
        hi, lo = int(expr.args[1]), int(expr.args[2])
        ae = _v_expr(a, var_widths)
        if a.width < hi + 1:
            ae = _v_width_expr(ae, a.width, hi + 1)
        if a.op == "var" and a.width >= hi + 1:
            return f"{a.args[0]}[{hi}:{lo}]" if hi != lo else f"{a.args[0]}[{lo}]"
        return f"(({ae}) >> {lo}) & {w}'d{(1 << w) - 1}"
    if op == "concat":
        parts = [_v_expr(p, var_widths) for p in expr.args]
        return "{" + ", ".join(parts) + "}" if len(parts) > 1 else parts[0]

    ae_node, be_node = expr.args[0], expr.args[1]
    cw = max(ae_node.width, be_node.width)
    signed_cmp = op in ("slt", "sle", "sgt", "sge")
    sa = _v_width_expr(_v_expr(ae_node, var_widths), ae_node.width, cw, signed=signed_cmp)
    sb = _v_width_expr(_v_expr(be_node, var_widths), be_node.width, cw, signed=signed_cmp)
    if op == "add":
        return _v_width_expr(f"(({sa}) + ({sb}))", cw, w)
    if op == "sub":
        return _v_width_expr(f"(({sa}) - ({sb}))", cw, w)
    if op == "mul":
        return _v_width_expr(f"(({sa}) * ({sb}))", cw, w)
    if op == "udiv":
        ones = f"{cw}'d{(1 << cw) - 1}"
        return _v_width_expr(f"(({sb}) == {cw}'d0 ? {ones} : (({sa}) / ({sb})))", cw, w)
    if op == "umod":
        return _v_width_expr(f"(({sb}) == {cw}'d0 ? ({sa}) : (({sa}) % ({sb})))", cw, w)
    if op == "and":
        return _v_width_expr(f"(({sa}) & ({sb}))", cw, w)
    if op == "or":
        return _v_width_expr(f"(({sa}) | ({sb}))", cw, w)
    if op == "xor":
        return _v_width_expr(f"(({sa}) ^ ({sb}))", cw, w)
    if op == "xnor":
        return _v_width_expr(f"(~(({sa}) ^ ({sb})))", cw, w)
    if op == "shl":
        return _v_width_expr(f"(({sa}) << ({sb}))", cw, w)
    if op == "lshr":
        return _v_width_expr(f"(({sa}) >> ({sb}))", cw, w)
    if op == "ashr":
        s_a = _v_width_expr(_v_expr(ae_node, var_widths), ae_node.width, w, signed=True)
        return f"($signed({s_a}) >>> ({_v_expr(be_node, var_widths)}))"
    if op == "eq":
        return _v_width_expr(f"(({sa}) == ({sb}) ? 1'b1 : 1'b0)", 1, w)
    if op == "ne":
        return _v_width_expr(f"(({sa}) != ({sb}) ? 1'b1 : 1'b0)", 1, w)
    if op == "ult":
        return _v_width_expr(f"(({sa}) < ({sb}) ? 1'b1 : 1'b0)", 1, w)
    if op == "ule":
        return _v_width_expr(f"(({sa}) <= ({sb}) ? 1'b1 : 1'b0)", 1, w)
    if op == "ugt":
        return _v_width_expr(f"(({sa}) > ({sb}) ? 1'b1 : 1'b0)", 1, w)
    if op == "uge":
        return _v_width_expr(f"(({sa}) >= ({sb}) ? 1'b1 : 1'b0)", 1, w)
    if op == "slt":
        return _v_width_expr(f"($signed({sa}) < $signed({sb}) ? 1'b1 : 1'b0)", 1, w)
    if op == "sle":
        return _v_width_expr(f"($signed({sa}) <= $signed({sb}) ? 1'b1 : 1'b0)", 1, w)
    if op == "sgt":
        return _v_width_expr(f"($signed({sa}) > $signed({sb}) ? 1'b1 : 1'b0)", 1, w)
    if op == "sge":
        return _v_width_expr(f"($signed({sa}) >= $signed({sb}) ? 1'b1 : 1'b0)", 1, w)
    raise ValueError(f"unsupported TickIR op for Verilog emission: {op}")


def _emit_mem_updates(mem_name: str, expr: Expr, var_widths: dict[str, int], indent: str = "    ") -> list[str]:
    if expr.op == "mem_var":
        return []
    if expr.op == "mem_store":
        base, addr, data = expr.args
        lines = _emit_mem_updates(mem_name, base, var_widths, indent)
        lines.append(f"{indent}{mem_name}[{_v_expr(addr, var_widths)}] <= {_v_expr(data, var_widths)};")
        return lines
    if expr.op == "ite":
        cond, t_br, f_br = expr.args
        t_lines = _emit_mem_updates(mem_name, t_br, var_widths, indent + "  ")
        f_lines = _emit_mem_updates(mem_name, f_br, var_widths, indent + "  ")
        out = [f"{indent}if (|({_v_expr(cond, var_widths)})) begin"]
        out.extend(t_lines)
        if f_lines:
            out.append(f"{indent}end else begin")
            out.extend(f_lines)
        out.append(f"{indent}end")
        return out
    return []


def emit_verilog_from_tickir(
    mod: TickModule,
    clk_name: str | None = None,
    emit_init: bool = False,
) -> str:
    """Emit canonical synthesizable Verilog-2005 from a TickModule (XR-FORMAL-003)."""
    in_names = {s.name for s in (*mod.inputs, *mod.undef_inputs)}
    has_seq = bool(mod.states or mod.memories)
    if clk_name is None:
        for cand in ("clk", "clk_i", "clock", "CLK"):
            if cand in in_names:
                clk_name = cand
                break
        else:
            clk_name = "clk"

    ports: list[str] = []
    if has_seq and clk_name not in in_names:
        ports.append(f"  input wire {clk_name}")
    for s in (*mod.inputs, *mod.undef_inputs):
        rng = f"[{s.width - 1}:0] " if s.width > 1 else ""
        ports.append(f"  input wire {rng}{s.name}")
    for o in mod.outputs:
        rng = f"[{o.width - 1}:0] " if o.width > 1 else ""
        ports.append(f"  output wire {rng}{o.name}")

    var_widths: dict[str, int] = {s.name: s.width for s in (*mod.inputs, *mod.undef_inputs, *mod.states)}
    for wname, wexpr in mod.wires.items():
        var_widths[wname] = wexpr.width

    lines = [
        f"module {mod.name} (",
        ",\n".join(ports),
        ");",
    ]
    for st in mod.states:
        rng = f"[{st.width - 1}:0] " if st.width > 1 else ""
        lines.append(f"  reg {rng}{st.name};")
    for mem in mod.memories:
        erng = f"[{mem.elem_width - 1}:0] " if mem.elem_width > 1 else ""
        lines.append(f"  reg {erng}{mem.name} [0:{mem.depth - 1}];")

    if emit_init and any(st.init is not None for st in mod.states):
        lines.append("  initial begin")
        for st in mod.states:
            if st.init is not None:
                lines.append(f"    {st.name} = {st.width}'d{st.init & ((1 << st.width) - 1)};")
        lines.append("  end")

    for wname, wexpr in topo_ordered_wires(mod.wires):
        rng = f"[{wexpr.width - 1}:0] " if wexpr.width > 1 else ""
        lines.append(f"  wire {rng}{wname} = {_v_expr(wexpr, var_widths)};")

    if has_seq:
        lines.append(f"  always @(posedge {clk_name}) begin")
        for st in mod.states:
            if st.name in mod.next_state:
                lines.append(f"    {st.name} <= {_v_expr(mod.next_state[st.name], var_widths)};")
        for mem in mod.memories:
            if mem.name in mod.next_mem:
                lines.extend(_emit_mem_updates(mem.name, mod.next_mem[mem.name], var_widths))
        lines.append("  end")

    for o in mod.outputs:
        if o.name in mod.output_exprs:
            lines.append(f"  assign {o.name} = {_v_expr(mod.output_exprs[o.name], var_widths)};")
        else:
            lines.append(f"  assign {o.name} = {o.width}'d0;")

    lines.append("endmodule")
    return "\n".join(lines) + "\n"


def run_yosys_equiv(
    gold_sv: pathlib.Path,
    gate_sv: pathlib.Path,
    top: str,
) -> dict[str, Any]:
    """Run Yosys `equiv_make` + `equiv_induct` miter between gold and gate netlists."""
    yosys = find_yosys()
    if not yosys:
        return {"ok": False, "reason": "yosys not found", "code": "XR-FORMAL-003"}
    with tempfile.TemporaryDirectory(prefix="xr_equiv_"):
        script = (
            f"read_verilog -sv {gold_sv}; prep -top {top}; design -stash gold; "
            f"read_verilog -sv {gate_sv}; prep -top {top}; design -stash gate; "
            f"design -copy-from gold -as gold {top}; "
            f"design -copy-from gate -as gate {top}; "
            f"equiv_make gold gate equiv; prep -top equiv; "
            f"equiv_simple; equiv_induct; equiv_status -assert"
        )
        proc = subprocess.run(
            [yosys, "-q", "-p", script],
            capture_output=True,
            text=True,
            check=False,
        )
        return {
            "ok": proc.returncode == 0,
            "code": "XR-FORMAL-003",
            "rc": proc.returncode,
            "stdout": proc.stdout.strip()[-1000:],
            "stderr": proc.stderr.strip()[-1000:],
        }


def check_equiv_z3(gold: TickModule, candidate: TickModule) -> dict[str, Any]:
    """Prove single-step output & next-state miter equivalence between two TickModules via Z3."""
    from .smt import _eval_z3, _load_z3

    z3 = _load_z3()
    if z3 is None:
        return {"ok": False, "reason": "z3 not available", "code": "XR-FORMAL-003"}

    s = z3.Solver()
    env: dict[str, Any] = {}
    for sig in (*gold.inputs, *gold.states, *gold.undef_inputs):
        env[sig.name] = z3.BitVec(sig.name, sig.width)
    for sig in (*candidate.inputs, *candidate.states, *candidate.undef_inputs):
        env.setdefault(sig.name, z3.BitVec(sig.name, sig.width))

    diffs = []
    for out in gold.outputs:
        if out.name not in gold.output_exprs or out.name not in candidate.output_exprs:
            continue
        lhs = _eval_z3(z3, gold.output_exprs[out.name], env, gold.wires)
        rhs = _eval_z3(z3, candidate.output_exprs[out.name], env, candidate.wires)
        diffs.append(lhs != rhs)
    for st in gold.states:
        if st.name not in gold.next_state or st.name not in candidate.next_state:
            continue
        lhs = _eval_z3(z3, gold.next_state[st.name], env, gold.wires)
        rhs = _eval_z3(z3, candidate.next_state[st.name], env, candidate.wires)
        diffs.append(lhs != rhs)

    if not diffs:
        return {"ok": False, "reason": "no shared outputs or states to compare", "code": "XR-FORMAL-003"}

    s.add(z3.Or(*diffs))
    res = s.check()
    return {
        "ok": res == z3.unsat,
        "code": "XR-FORMAL-003",
        "result": str(res),
        "counterexample": str(s.model()) if res == z3.sat else None,
    }


def verify_tickir_roundtrip_equiv(
    rtl_sv: pathlib.Path,
    top: str | None = None,
) -> dict[str, Any]:
    """Lift RTL -> TickIR -> canonical Verilog and prove RTL == TickIR via Z3 + Yosys equiv_induct."""
    gold_mod = lift_verilog_to_tickir(rtl_sv, top=top)
    with tempfile.TemporaryDirectory(prefix="xr_rt_equiv_") as td:
        gate_v = pathlib.Path(td) / f"{gold_mod.name}_tickir.v"
        gate_v.write_text(emit_verilog_from_tickir(gold_mod), encoding="utf-8", newline="\n")
        gate_mod = lift_verilog_to_tickir(gate_v, top=gold_mod.name)
        z3_res = check_equiv_z3(gold_mod, gate_mod)
        yosys_ran = not gold_mod.undef_inputs and not gold_mod.memories and find_yosys() is not None
        if yosys_ran:
            yosys_res = run_yosys_equiv(rtl_sv, gate_v, gold_mod.name)
        else:
            yosys_res = {"ok": True, "skipped": True, "reason": "undef_inputs/memories or yosys unavailable"}
        return {
            "ok": bool(z3_res.get("ok")) and bool(yosys_res.get("ok")),
            "code": "XR-FORMAL-003",
            "module": gold_mod.name,
            "z3_miter": z3_res,
            "yosys_equiv": yosys_res,
        }
