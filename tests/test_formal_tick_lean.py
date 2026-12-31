"""Tests for TickIR, Yosys RTLIL lift, Z3 equiv, 5 compiler theorems, and Lean 4 emit."""
from __future__ import annotations

import pathlib

from xirang.core.diag import CHECKS
from xirang.core.tick import Expr, Property, Signal, TickModule
from xirang.formal import (
    check_equiv_z3,
    check_non_vacuity,
    check_properties_z3,
    emit_lean4_bundle,
    emit_lean4_module,
    find_yosys,
    lift_rtlil_json,
    lift_verilog_to_tickir,
    run_mutation_kill,
    verify_all_compiler_theorems,
)
from xirang.formal.lean4 import find_lake


def _sample_counter() -> TickModule:
    return TickModule(
        name="cnt",
        inputs=[Signal("en", 1, "input")],
        outputs=[Signal("out", 4, "output")],
        states=[Signal("q", 4, "state", init=0)],
        next_state={
            "q": Expr.ite(
                Expr.var("en", 1),
                Expr.binary("add", Expr.var("q", 4), Expr.const(1, 4), 4),
                Expr.var("q", 4),
            )
        },
        output_exprs={"out": Expr.var("q", 4)},
        properties=[
            Property("en_high", Expr.var("en", 1), kind="assume"),
            Property("neq_15_at_start", Expr.binary("ne", Expr.var("q", 4), Expr.const(15, 4), 1), kind="assert"),
            Property("reach_2", Expr.binary("eq", Expr.var("q", 4), Expr.const(2, 4), 1), kind="cover"),
        ],
    )


def test_compat_shims_for_shoumu():
    import xirang_core.diag as legacy_diag
    import xirang.core.diag as new_diag

    assert legacy_diag.CHECKS is new_diag.CHECKS


def test_formal_diag_codes_registered():
    for code in (
        "XR-FORMAL-001",
        "XR-FORMAL-002",
        "XR-FORMAL-003",
        "XR-FORMAL-004",
        "XR-FORMAL-005",
        "XR-FORMAL-006",
        "XR-FORMAL-007",
        "XR-FORMAL-008",
        "XR-FORMAL-009",
        "XR-FORMAL-010",
    ):
        assert code in CHECKS


def test_tickir_well_formed_and_digest():
    m = _sample_counter()
    assert m.check_well_formed() == []
    assert len(m.digest()) == 64


def test_five_compiler_theorems():
    res = verify_all_compiler_theorems()
    assert res["ok"], res
    assert len(res["theorems"]) == 5


def test_bmc_non_vacuity_mutation_and_equiv():
    m = _sample_counter()
    bmc = check_properties_z3(m, depth=3)
    assert bmc["ok"], bmc
    nv = check_non_vacuity(m, depth=2)
    assert nv["ok"], nv
    mk = run_mutation_kill(m, depth=3)
    assert mk["ok"] and mk["killed"], mk
    eq = check_equiv_z3(m, m)
    assert eq["ok"], eq


def test_rtlil_lift_with_x_undef_in():
    rtlil = {
        "modules": {
            "mini": {
                "ports": {
                    "a": {"direction": "input", "bits": [2]},
                    "y": {"direction": "output", "bits": ["x"]},
                },
                "cells": {},
                "netnames": {},
            }
        }
    }
    m = lift_rtlil_json(rtlil)
    assert m.name == "mini"
    assert len(m.undef_inputs) == 1
    assert m.metadata["xr_formal_002_undef_count"] == 1


def test_yosys_verilog_lift(tmp_path: pathlib.Path):
    if not find_yosys():
        return
    sv = tmp_path / "inc.sv"
    sv.write_text(
        "module inc(input logic clk, input logic rst, input logic en, output logic [3:0] q);\n"
        "  always_ff @(posedge clk) begin\n"
        "    if (rst) q <= 4'd0;\n"
        "    else if (en) q <= q + 4'd1;\n"
        "  end\n"
        "endmodule\n",
        encoding="utf-8",
    )
    m = lift_verilog_to_tickir(sv, top="inc")
    assert m.check_well_formed() == []
    assert m.name == "inc"


def test_lean4_emit_zero_sorry(tmp_path: pathlib.Path):
    m = _sample_counter()
    code = emit_lean4_module(m)
    assert "sorry" not in code
    assert "axiom" not in code
    bundle = emit_lean4_bundle(m, tmp_path / "lean_pkg")
    for f in bundle.files:
        txt = f.read_text(encoding="utf-8")
        assert "sorry" not in txt
        assert "axiom " not in txt
    if find_lake():
        built = bundle.build()
        assert built["ok"], built
