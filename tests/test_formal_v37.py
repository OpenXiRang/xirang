"""Verify OxrLean CohDir/OooRob zero-sorry Lean 4 libraries and solver scaling benchmark."""
from __future__ import annotations

import pathlib
import tempfile

import pytest

from xirang.core.tick import Expr, Property, Signal, TickModule
from xirang.formal import (
    benchmark_solver_scaling,
    emit_coh_dir_lean,
    emit_lean4_bundle,
    emit_ooo_rob_lean,
)
from xirang.formal.lean4 import find_lake


def _sample_counter_mod() -> TickModule:
    cnt_v = Expr.var("cnt", 4)
    en_v = Expr.var("en", 1)
    nxt = Expr.ite(en_v, Expr.binary("add", cnt_v, Expr.const(1, 4), 4), cnt_v)
    bounded = Expr.binary("ule", cnt_v, Expr.const(15, 4), 1)
    return TickModule(
        name="cnt4_bench",
        inputs=(Signal("en", 1, kind="input"),),
        outputs=(Signal("q", 4, kind="output"),),
        states=(Signal("cnt", 4, kind="state", init=0),),
        next_state={"cnt": nxt},
        output_exprs={"q": cnt_v},
        properties=(
            Property("p_bound", bounded, kind="assert", code="USER"),
            Property("c_en", en_v, kind="cover", code="XR-FORMAL-004"),
        ),
    )


def test_solver_scaling_benchmark_consistent():
    mod = _sample_counter_mod()
    res = benchmark_solver_scaling(mod, depths=(1, 2, 4, 8))
    assert res["ok"] is True
    assert res["non_vacuous"] is True
    assert res["verdict_consistent"] is True
    assert res["state_bits"] == 4
    assert len(res["scaling"]) == 4
    assert all(r["z3_ok"] for r in res["scaling"])
    assert res["kinduct"]["z3_ok"] is True


def test_lean4_cohdir_and_ooorob_zero_sorry():
    cd = emit_coh_dir_lean()
    rob = emit_ooo_rob_lean()
    assert "sorry" not in cd and "axiom " not in cd
    assert "sorry" not in rob and "axiom " not in rob
    if not find_lake():
        pytest.skip("lake not installed")
    with tempfile.TemporaryDirectory() as td:
        bundle = emit_lean4_bundle(_sample_counter_mod(), pathlib.Path(td))
        res = bundle.build()
        assert res["ok"] is True, f"lake build failed: {res}"
