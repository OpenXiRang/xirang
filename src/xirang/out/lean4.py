"""Lean 4 zero-sorry export target adapter for xirang.out."""
from __future__ import annotations

from xirang.core.tick import Expr, Property, Signal, TickModule
from xirang.formal.lean4 import emit_lean4_module

from .target import Ctx, target


@target(name="lean4", ext=".lean", desc="Zero-sorry Lean 4 Std.BitVec transition model")
def _lean4(ctx: Ctx) -> str:
    mod = TickModule(
        name=ctx.res.top,
        inputs=[Signal("req_valid", 1, "input"), Signal("req_ready", 1, "input")],
        outputs=[Signal("out_valid", 1, "output")],
        states=[Signal("held", 1, "state", init=0)],
        next_state={
            "held": Expr.ite(
                Expr.binary("and", Expr.var("held", 1), Expr.unary("lnot", Expr.var("req_ready", 1), 1), 1),
                Expr.const(1, 1),
                Expr.var("req_valid", 1),
            )
        },
        output_exprs={"out_valid": Expr.var("held", 1)},
        properties=[Property("hold_stable", Expr.var("held", 1), kind="cover", code="XR-FORMAL-004")],
        metadata={"source": "xirang-assembly-ir"},
    )
    return emit_lean4_module(mod)
