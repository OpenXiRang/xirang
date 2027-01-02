"""TickIR: typed finite-bitwidth synchronous transition system with memory arrays."""
from __future__ import annotations

import dataclasses
import graphlib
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
class MemArray:
    name: str
    addr_width: int
    elem_width: int
    depth: int
    init: tuple[int, ...] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "addr_width": self.addr_width,
            "elem_width": self.elem_width,
            "depth": self.depth,
            "init": list(self.init) if self.init is not None else None,
        }


@dataclasses.dataclass(frozen=True)
class Expr:
    """Pure finite-bitwidth and array expression AST."""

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
    def mem_var(name: str, elem_width: int) -> "Expr":
        return Expr("mem_var", elem_width, (name,))

    @staticmethod
    def mem_read(mem_name: str, addr: "Expr", elem_width: int) -> "Expr":
        return Expr("mem_read", elem_width, (mem_name, addr))

    @staticmethod
    def mem_store(mem_expr: "Expr", addr: "Expr", data: "Expr") -> "Expr":
        return Expr("mem_store", data.width, (mem_expr, addr, data))

    @staticmethod
    def unary(op: str, a: "Expr", width: int | None = None) -> "Expr":
        return Expr(op, a.width if width is None else width, (a,))

    @staticmethod
    def zext(a: "Expr", width: int) -> "Expr":
        return a if a.width == width else Expr("zext", width, (a,))

    @staticmethod
    def sext(a: "Expr", width: int) -> "Expr":
        return a if a.width == width else Expr("sext", width, (a,))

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
    memories: list[MemArray] = dataclasses.field(default_factory=list)
    wires: dict[str, Expr] = dataclasses.field(default_factory=dict)
    next_state: dict[str, Expr] = dataclasses.field(default_factory=dict)
    next_mem: dict[str, Expr] = dataclasses.field(default_factory=dict)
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
        """Verify XR-FORMAL-001: positive widths, unique names, closed widths and memories."""
        errors: list[str] = []
        seen: set[str] = set()
        for sig in (*self.inputs, *self.outputs, *self.states, *self.undef_inputs):
            if sig.width <= 0:
                errors.append(f"XR-FORMAL-001: signal '{sig.name}' has non-positive width {sig.width}")
            if sig.name in seen:
                errors.append(f"XR-FORMAL-001: duplicate signal '{sig.name}'")
            seen.add(sig.name)
        seen_mem: set[str] = set()
        for mem in self.memories:
            if mem.addr_width <= 0 or mem.elem_width <= 0 or mem.depth <= 0:
                errors.append(f"XR-FORMAL-001: memory '{mem.name}' has invalid geometry")
            if mem.name in seen_mem:
                errors.append(f"XR-FORMAL-001: duplicate memory '{mem.name}'")
            seen_mem.add(mem.name)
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
            "schema": "openxirang.tickir.v2",
            "name": self.name,
            "inputs": [s.to_dict() for s in self.inputs],
            "outputs": [s.to_dict() for s in self.outputs],
            "states": [s.to_dict() for s in self.states],
            "undef_inputs": [s.to_dict() for s in self.undef_inputs],
            "memories": [m.to_dict() for m in self.memories],
            "wires": {k: v.to_dict() for k, v in sorted(self.wires.items())},
            "next_state": {k: v.to_dict() for k, v in sorted(self.next_state.items())},
            "next_mem": {k: v.to_dict() for k, v in sorted(self.next_mem.items())},
            "output_exprs": {k: v.to_dict() for k, v in sorted(self.output_exprs.items())},
            "properties": [p.to_dict() for p in self.properties],
            "metadata": self.metadata,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, indent=2)

    def digest(self) -> str:
        raw = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()


def _mask(w: int) -> int:
    return (1 << max(1, w)) - 1


def _to_signed(v: int, w: int) -> int:
    w = max(1, w)
    v &= _mask(w)
    if v & (1 << (w - 1)):
        return v - (1 << w)
    return v


def _eval_expr_py(
    expr: Expr,
    env: dict[str, int],
    wires: dict[str, Expr],
    mems: dict[str, dict[int, int]],
    wire_cache: dict[str, int],
) -> Any:
    op = expr.op
    w = max(1, expr.width)
    m = _mask(w)
    if op == "const":
        return int(expr.args[0]) & m
    if op == "var":
        name = str(expr.args[0])
        if name in env:
            return int(env[name]) & m
        if name in wire_cache:
            return wire_cache[name] & m
        if name in wires:
            val = int(_eval_expr_py(wires[name], env, wires, mems, wire_cache)) & _mask(wires[name].width)
            wire_cache[name] = val
            return val & m
        return 0
    if op == "mem_var":
        return dict(mems.get(str(expr.args[0]), {}))
    if op == "mem_read":
        mname = str(expr.args[0])
        addr = int(_eval_expr_py(expr.args[1], env, wires, mems, wire_cache))
        return int(mems.get(mname, {}).get(addr, 0)) & m
    if op == "mem_store":
        base = dict(_eval_expr_py(expr.args[0], env, wires, mems, wire_cache))
        addr = int(_eval_expr_py(expr.args[1], env, wires, mems, wire_cache))
        data = int(_eval_expr_py(expr.args[2], env, wires, mems, wire_cache)) & _mask(expr.args[2].width)
        base[addr] = data
        return base
    if op == "zext":
        ae: Expr = expr.args[0]
        return (int(_eval_expr_py(ae, env, wires, mems, wire_cache)) & _mask(ae.width)) & m
    if op == "sext":
        ae = expr.args[0]
        return _to_signed(int(_eval_expr_py(ae, env, wires, mems, wire_cache)), ae.width) & m
    if op == "not":
        return (~int(_eval_expr_py(expr.args[0], env, wires, mems, wire_cache))) & m
    if op == "lnot":
        return 1 if int(_eval_expr_py(expr.args[0], env, wires, mems, wire_cache)) == 0 else 0
    if op == "neg":
        return (-int(_eval_expr_py(expr.args[0], env, wires, mems, wire_cache))) & m
    if op == "red_and":
        ae = expr.args[0]
        return 1 if (int(_eval_expr_py(ae, env, wires, mems, wire_cache)) & _mask(ae.width)) == _mask(ae.width) else 0
    if op == "red_or":
        ae = expr.args[0]
        return 1 if (int(_eval_expr_py(ae, env, wires, mems, wire_cache)) & _mask(ae.width)) != 0 else 0
    if op == "red_xor":
        ae = expr.args[0]
        return (int(_eval_expr_py(ae, env, wires, mems, wire_cache)) & _mask(ae.width)).bit_count() & 1
    if op == "ite":
        c = int(_eval_expr_py(expr.args[0], env, wires, mems, wire_cache))
        branch = expr.args[1] if c != 0 else expr.args[2]
        res = _eval_expr_py(branch, env, wires, mems, wire_cache)
        return res if isinstance(res, dict) else (int(res) & m)
    if op == "slice":
        a = int(_eval_expr_py(expr.args[0], env, wires, mems, wire_cache))
        hi, lo = int(expr.args[1]), int(expr.args[2])
        return (a >> lo) & _mask(hi - lo + 1)
    if op == "concat":
        acc = 0
        for p in expr.args:
            pw = max(1, p.width)
            acc = (acc << pw) | (int(_eval_expr_py(p, env, wires, mems, wire_cache)) & _mask(pw))
        return acc & m

    ae, be = expr.args[0], expr.args[1]
    a = int(_eval_expr_py(ae, env, wires, mems, wire_cache))
    b = int(_eval_expr_py(be, env, wires, mems, wire_cache))
    cw = max(ae.width, be.width)
    am = a & _mask(cw)
    bm = b & _mask(cw)
    if op == "add":
        return (am + bm) & m
    if op == "sub":
        return (am - bm) & m
    if op == "mul":
        return (am * bm) & m
    if op == "udiv":
        return (am // bm) & m if bm != 0 else m
    if op == "umod":
        return (am % bm) & m if bm != 0 else am & m
    if op == "and":
        return (am & bm) & m
    if op == "or":
        return (am | bm) & m
    if op == "xor":
        return (am ^ bm) & m
    if op == "xnor":
        return (~(am ^ bm)) & m
    if op == "shl":
        return (am << bm) & m if bm < max(cw, w) else 0
    if op == "lshr":
        return (am >> bm) & m if bm < cw else 0
    if op == "ashr":
        sa = _to_signed(a, ae.width)
        return (sa >> min(bm, ae.width)) & m
    if op == "eq":
        return 1 if am == bm else 0
    if op == "ne":
        return 1 if am != bm else 0
    if op == "ult":
        return 1 if am < bm else 0
    if op == "ule":
        return 1 if am <= bm else 0
    if op == "ugt":
        return 1 if am > bm else 0
    if op == "uge":
        return 1 if am >= bm else 0
    if op == "slt":
        return 1 if _to_signed(a, ae.width) < _to_signed(b, be.width) else 0
    if op == "sle":
        return 1 if _to_signed(a, ae.width) <= _to_signed(b, be.width) else 0
    if op == "sgt":
        return 1 if _to_signed(a, ae.width) > _to_signed(b, be.width) else 0
    if op == "sge":
        return 1 if _to_signed(a, ae.width) >= _to_signed(b, be.width) else 0
    raise ValueError(f"unsupported TickIR op: {op}")


def eval_tick_step(
    mod: TickModule,
    state: dict[str, int],
    mems: dict[str, dict[int, int]],
    inputs: dict[str, int],
) -> tuple[dict[str, int], dict[str, int], dict[str, dict[int, int]]]:
    """Execute one cycle of a TickModule purely in Python (returns outputs, next_state, next_mems)."""
    env: dict[str, int] = {}
    for s in (*mod.inputs, *mod.undef_inputs):
        env[s.name] = int(inputs.get(s.name, 0)) & _mask(s.width)
    for st in mod.states:
        default_v = st.init if st.init is not None else 0
        env[st.name] = int(state.get(st.name, default_v)) & _mask(st.width)

    wire_cache: dict[str, int] = {}
    outputs: dict[str, int] = {}
    for o in mod.outputs:
        expr = mod.output_exprs.get(o.name)
        outputs[o.name] = int(_eval_expr_py(expr, env, mod.wires, mems, wire_cache)) & _mask(o.width) if expr else 0

    nxt_state: dict[str, int] = {}
    for st in mod.states:
        expr = mod.next_state.get(st.name)
        nxt_state[st.name] = (
            int(_eval_expr_py(expr, env, mod.wires, mems, wire_cache)) & _mask(st.width)
            if expr
            else env[st.name]
        )

    nxt_mems: dict[str, dict[int, int]] = {}
    for mem in mod.memories:
        expr = mod.next_mem.get(mem.name)
        nxt_mems[mem.name] = dict(_eval_expr_py(expr, env, mod.wires, mems, wire_cache)) if expr else dict(mems.get(mem.name, {}))

    return outputs, nxt_state, nxt_mems


def _expr_var_refs(expr: Expr, out: set[str]) -> None:
    if expr.op == "var" and expr.args:
        out.add(str(expr.args[0]))
        return
    for a in expr.args:
        if isinstance(a, Expr):
            _expr_var_refs(a, out)


def topo_ordered_wires(wires: dict[str, Expr]) -> list[tuple[str, Expr]]:
    """Return wires in topological dependency order (definitions before consumers)."""
    if not wires:
        return []
    sorter: graphlib.TopologicalSorter[str] = graphlib.TopologicalSorter()
    for name in sorted(wires):
        refs: set[str] = set()
        _expr_var_refs(wires[name], refs)
        deps = sorted(r for r in refs if r in wires and r != name)
        sorter.add(name, *deps)
    try:
        order = list(sorter.static_order())
    except graphlib.CycleError:
        return sorted(wires.items())
    return [(n, wires[n]) for n in order if n in wires]


@dataclasses.dataclass(frozen=True, slots=True)
class AsyncTickMachine:
    """Multi-clock asynchronous interleaving transition system (XR-CDC-FORMAL)."""

    name: str
    domains: dict[str, TickModule]
    bindings: tuple[tuple[str, str, str, str], ...] = ()
    properties: tuple[Property, ...] = ()

    def check_well_formed(self) -> list[str]:
        errors: list[str] = []
        if not self.domains:
            errors.append("XR-FORMAL-001: AsyncTickMachine must define at least one clock domain")
        for dom_name, mod in sorted(self.domains.items()):
            for err in mod.check_well_formed():
                errors.append(f"{dom_name}: {err}")
        for src_dom, src_sig, dst_dom, dst_sig in self.bindings:
            if src_dom not in self.domains:
                errors.append(f"XR-FORMAL-001: unknown source domain '{src_dom}'")
                continue
            if dst_dom not in self.domains:
                errors.append(f"XR-FORMAL-001: unknown destination domain '{dst_dom}'")
                continue
            s_all = self.domains[src_dom].all_signals()
            d_all = self.domains[dst_dom].all_signals()
            if src_sig not in s_all:
                errors.append(f"XR-FORMAL-001: unknown source signal '{src_dom}.{src_sig}'")
            if dst_sig not in d_all:
                errors.append(f"XR-FORMAL-001: unknown destination signal '{dst_dom}.{dst_sig}'")
            if src_sig in s_all and dst_sig in d_all and s_all[src_sig].width != d_all[dst_sig].width:
                errors.append(
                    f"XR-FORMAL-001: binding width mismatch '{src_dom}.{src_sig}' "
                    f"({s_all[src_sig].width}) != '{dst_dom}.{dst_sig}' ({d_all[dst_sig].width})"
                )
        return errors


__all__ = [
    "AsyncTickMachine",
    "Expr",
    "MemArray",
    "Property",
    "Signal",
    "TickModule",
    "eval_tick_step",
    "topo_ordered_wires",
]
