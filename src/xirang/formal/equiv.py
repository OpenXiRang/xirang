"""Equivalence checking for TickIR lowering (XR-FORMAL-003)."""
from __future__ import annotations

import pathlib
import subprocess
import tempfile
from typing import Any

from xirang.core.tick import TickModule

from .lift import find_yosys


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
