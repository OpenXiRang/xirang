"""TickIR: typed finite-bitwidth synchronous transition system for native formal verification."""
from __future__ import annotations

import dataclasses
import hashlib
import json
from typing import Any


@dataclasses.dataclass(frozen=True)
class Signal:
    name: str
    width: int
    kind: str = "input"  # input | output | state | wire | undef_in
    init: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "width": self.width,
            "kind": self.kind,
            "init": self.init,
        }


@dataclasses.dataclass(frozen=True)
class Expr:
    """Minimal pure bitvector AST over finite widths."""

    op: str
    width: int
    args: tuple[Any, ...] = ()

    @staticmethod
    def const(value: int, width: int) -> "Expr":
        mask = (1 << width) - 1 if width > 0 else 0
        return Expr("const", width, (int(value) & mask,))

    @staticmethod
    def var(name: str, width: int) -> "Expr":
        return Expr("var", width, (name,))

    @staticmethod
    def unary(op: str, a: "Expr", width: int | None = None) -> "Expr":
        return Expr(op, a.width if width is None else width, (a,))

    @staticmethod
    def binary(op: str, a: "Expr", b: "Expr", width: int | None = None) -> "Expr":
        return Expr(op, a.width if width is None else width, (a, b))

    @staticmethod
    def ite(cond: "Expr", t: "Expr", f: "Expr") -> "Expr":
        return Expr("ite", t.width, (cond, t, f))

    @staticmethod
    def slice(a: "Expr", hi: int, lo: int) -> "Expr":
        return Expr("slice", hi - lo + 1, (a, hi, lo))

    @staticmethod
    def concat(*parts: "Expr") -> "Expr":
        return Expr("concat", sum(p.width for p in parts), parts)

    def to_dict(self) -> dict[str, Any]:
        def _enc(x: Any) -> Any:
            return x.to_dict() if isinstance(x, Expr) else x

        return {"op": self.op, "width": self.width, "args": [_enc(a) for a in self.args]}


@dataclasses.dataclass(frozen=True)
class Property:
    name: str
    expr: Expr
    kind: str = "assert"  # assert | assume | cover
    code: str = "XR-FORMAL-001"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "code": self.code,
            "expr": self.expr.to_dict(),
        }


@dataclasses.dataclass
class TickModule:
    name: str
    inputs: list[Signal] = dataclasses.field(default_factory=list)
    outputs: list[Signal] = dataclasses.field(default_factory=list)
    states: list[Signal] = dataclasses.field(default_factory=list)
    undef_inputs: list[Signal] = dataclasses.field(default_factory=list)
    wires: dict[str, Expr] = dataclasses.field(default_factory=dict)
    next_state: dict[str, Expr] = dataclasses.field(default_factory=dict)
    output_exprs: dict[str, Expr] = dataclasses.field(default_factory=dict)
    properties: list[Property] = dataclasses.field(default_factory=list)
    metadata: dict[str, Any] = dataclasses.field(default_factory=dict)

    def all_signals(self) -> dict[str, Signal]:
        out: dict[str, Signal] = {}
        for group in (self.inputs, self.outputs, self.states, self.undef_inputs):
            for sig in group:
                out[sig.name] = sig
        return out

    def check_well_formed(self) -> list[str]:
        """Verify XR-FORMAL-001: positive widths, unique names, closed next/output widths."""
        errors: list[str] = []
        seen: set[str] = set()
        for sig in (*self.inputs, *self.outputs, *self.states, *self.undef_inputs):
            if sig.width <= 0:
                errors.append(f"XR-FORMAL-001: signal '{sig.name}' has non-positive width {sig.width}")
            if sig.name in seen:
                errors.append(f"XR-FORMAL-001: duplicate signal '{sig.name}'")
            seen.add(sig.name)
        for st in self.states:
            if st.name in self.next_state and self.next_state[st.name].width != st.width:
                errors.append(
                    f"XR-FORMAL-001: next_state width mismatch for '{st.name}': "
                    f"{self.next_state[st.name].width} != {st.width}"
                )
        for out in self.outputs:
            if out.name in self.output_exprs and self.output_exprs[out.name].width != out.width:
                errors.append(
                    f"XR-FORMAL-001: output width mismatch for '{out.name}': "
                    f"{self.output_exprs[out.name].width} != {out.width}"
                )
        return errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "openxirang.tickir.v1",
            "name": self.name,
            "inputs": [s.to_dict() for s in self.inputs],
            "outputs": [s.to_dict() for s in self.outputs],
            "states": [s.to_dict() for s in self.states],
            "undef_inputs": [s.to_dict() for s in self.undef_inputs],
            "wires": {k: v.to_dict() for k, v in sorted(self.wires.items())},
            "next_state": {k: v.to_dict() for k, v in sorted(self.next_state.items())},
            "output_exprs": {k: v.to_dict() for k, v in sorted(self.output_exprs.items())},
            "properties": [p.to_dict() for p in self.properties],
            "metadata": self.metadata,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, indent=2)

    def digest(self) -> str:
        raw = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()
