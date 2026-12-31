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


def test_mem_array_and_kinduct():
    from xirang.core.tick import MemArray, eval_tick_step
    from xirang.formal import check_properties_kinduct

    # Pure-Python TickIR cycle sim check
    c = _sample_counter()
    o0, s1, _ = eval_tick_step(c, {"q": 0}, {}, {"en": 1})
    assert o0["out"] == 0 and s1["q"] == 1
    o1, s2, _ = eval_tick_step(c, s1, {}, {"en": 1})
    assert o1["out"] == 1 and s2["q"] == 2

    # Unbounded k-induction via Bitwuzla (or Z3 fallback) on handshake stability
    hs = TickModule(
        name="hs_ki",
        inputs=[Signal("en", 1, "input"), Signal("rdy", 1, "input")],
        outputs=[Signal("vld", 1, "output")],
        states=[Signal("q", 1, "state", init=1)],
        next_state={
            "q": Expr.ite(
                Expr.binary("and", Expr.var("q", 1), Expr.unary("lnot", Expr.var("rdy", 1), 1), 1),
                Expr.const(1, 1),
                Expr.var("en", 1),
            )
        },
        output_exprs={"vld": Expr.var("q", 1)},
        properties=[
            Property("bp", Expr.binary("eq", Expr.var("rdy", 1), Expr.const(0, 1), 1), kind="assume"),
            Property("hold", Expr.var("q", 1), kind="assert", code="XR-FORMAL-006"),
        ],
    )
    ki = check_properties_kinduct(hs, k=2, engine="auto")
    assert ki["ok"], ki

    # QF_ABV memory array lift & Z3 BMC check
    mem_mod = TickModule(
        name="rf_mem",
        inputs=[Signal("we", 1, "input"), Signal("wa", 2, "input"), Signal("wd", 8, "input"), Signal("ra", 2, "input")],
        outputs=[Signal("rd", 8, "output")],
        memories=[MemArray("rf", addr_width=2, elem_width=8, depth=4)],
        next_mem={
            "rf": Expr.ite(
                Expr.var("we", 1),
                Expr.mem_store(Expr.mem_var("rf", 8), Expr.var("wa", 2), Expr.var("wd", 8)),
                Expr.mem_var("rf", 8),
            )
        },
        output_exprs={"rd": Expr.mem_read("rf", Expr.var("ra", 2), 8)},
        properties=[
            Property("we_low", Expr.binary("eq", Expr.var("we", 1), Expr.const(0, 1), 1), kind="assume"),
            Property("rd_zero", Expr.binary("eq", Expr.mem_read("rf", Expr.var("ra", 2), 8), Expr.const(0, 8), 1), kind="assert"),
        ],
    )
    assert mem_mod.check_well_formed() == []
    m_res = check_properties_z3(mem_mod, depth=2, engine="auto")
    assert m_res["ok"], m_res


def test_yosys_pmux_signed_and_mem_lift(tmp_path: pathlib.Path):
    if not find_yosys():
        return
    sv = tmp_path / "alu_mem.sv"
    sv.write_text(
        """module alu_mem(
  input logic clk, input logic we, input logic [1:0] wa, input logic [7:0] wd,
  input logic [1:0] ra, input logic signed [7:0] a, input logic signed [7:0] b,
  input logic [1:0] sel, output logic [7:0] rd, output logic [7:0] y
);
  logic [7:0] mem [0:3];
  always_ff @(posedge clk) if (we) mem[wa] <= wd;
  assign rd = mem[ra];
  always_comb begin
    case (sel)
      2'd0: y = a + b;
      2'd1: y = a >>> b[2:0];
      2'd2: y = a * b;
      default: y = (a < b) ? 8'd1 : 8'd0;
    endcase
  end
endmodule
""",
        encoding="utf-8",
    )
    m_arr = lift_verilog_to_tickir(sv, top="alu_mem", flatten_memories=False)
    assert m_arr.check_well_formed() == []
    assert len(m_arr.memories) == 1
    m_flat = lift_verilog_to_tickir(sv, top="alu_mem", flatten_memories=True)
    assert m_flat.check_well_formed() == []
    assert len(m_flat.memories) == 0


def test_procmux_wire_topo_order_lean4_and_smt(tmp_path) -> None:
    """Multi-$procmux wire graphs (e.g. w_procmux_12 -> w_procmux_9) must emit in topo order."""
    from xirang.core.tick import Expr, Property, Signal, TickModule, topo_ordered_wires
    from xirang.formal.lean4 import emit_lean4_bundle, find_lake
    from xirang.formal.smt import check_properties_kinduct

    mod = TickModule(
        name="procmux_topo",
        inputs=[Signal("rst", 1, "input"), Signal("en", 1, "input"), Signal("imm", 8, "input")],
        outputs=[Signal("rd", 8, "output")],
        states=[Signal("q", 8, "state", init=0)],
        wires={
            "w_procmux_1": Expr.ite(Expr.var("rst", 1), Expr.const(0, 8), Expr.var("w_procmux_9", 8)),
            "w_procmux_12": Expr.binary("add", Expr.var("w_procmux_9", 8), Expr.const(1, 8), 8),
            "w_procmux_9": Expr.ite(
                Expr.var("en", 1),
                Expr.binary("add", Expr.var("q", 8), Expr.var("imm", 8), 8),
                Expr.var("q", 8),
            ),
        },
        next_state={"q": Expr.var("w_procmux_1", 8)},
        output_exprs={"rd": Expr.var("w_procmux_12", 8)},
        properties=[
            Property("rst_hi", Expr.var("rst", 1), kind="assume"),
            Property("q_zero", Expr.binary("eq", Expr.var("w_procmux_1", 8), Expr.const(0, 8), 1), kind="assert"),
        ],
    )
    order = [name for name, _ in topo_ordered_wires(mod.wires)]
    assert order.index("w_procmux_9") < order.index("w_procmux_1")
    assert order.index("w_procmux_9") < order.index("w_procmux_12")
    assert check_properties_kinduct(mod, k=2)["ok"]
    bundle = emit_lean4_bundle(mod, tmp_path / "lean_topo")
    lean_code = (tmp_path / "lean_topo/OxrLean/Procmux_topo.lean").read_text(encoding="utf-8")
    assert lean_code.index("let w_procmux_9") < lean_code.index("let w_procmux_1 ")
    if find_lake():
        built = bundle.build()
        assert built["ok"], built


def test_burch_dill_unbounded_lean4_kernel(tmp_path) -> None:
    """Verify OxrLean.BurchDill unbounded trace refinement builds with 0 sorry / 0 axiom."""
    from xirang.core.tick import Expr, Signal, TickModule
    from xirang.formal.lean4 import emit_lean4_bundle, find_lake

    mod = TickModule(
        name="bd_smoke",
        inputs=[Signal("a", 8, "input"), Signal("s", 3, "input")],
        outputs=[Signal("y", 8, "output")],
        states=[Signal("r", 8, "state", init=0)],
        next_state={"r": Expr.binary("ashr", Expr.var("a", 8), Expr.var("s", 3), 8)},
        output_exprs={"y": Expr.var("r", 8)},
    )
    bundle = emit_lean4_bundle(mod, tmp_path / "lean_bd")
    bd_code = (tmp_path / "lean_bd/OxrLean/BurchDill.lean").read_text(encoding="utf-8")
    assert "sorry" not in bd_code and "axiom " not in bd_code
    assert "specPipe_unbounded_refines_sail" in bd_code
    sail_code = (tmp_path / "lean_bd/OxrLean/SailRiscv.lean").read_text(encoding="utf-8")
    assert ".toNat" not in sail_code
    if find_lake():
        built = bundle.build()
        assert built["ok"], built


def test_lift_user_net_state_naming(tmp_path) -> None:
    """Verify lifted TickIR uses deterministic user netnames for flip-flop state fields."""
    from xirang.formal import find_yosys, lift_verilog_to_tickir

    if not find_yosys():
        return
    sv = tmp_path / "named_reg.sv"
    sv.write_text(
        """module named_reg(input logic clk, input logic rst, input logic [7:0] d, output logic [7:0] q);
  logic [7:0] acc_state;
  always_ff @(posedge clk) begin
    if (rst) acc_state <= 8'd0;
    else acc_state <= acc_state + d;
  end
  assign q = acc_state;
endmodule
""",
        encoding="utf-8",
    )
    mod = lift_verilog_to_tickir(sv, top="named_reg", flatten_memories=False)
    assert mod.check_well_formed() == []
    assert [s.name for s in mod.states] == ["st_acc_state"]
