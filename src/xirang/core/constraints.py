"""Dual-barrier parameter constraint validation and safe AST evaluator (XR-PARAM-001)."""
from __future__ import annotations

import ast
import math
from collections.abc import Mapping
from typing import Any

from .errors import Bad
from .when import match_val, match_when

_ALLOWED_FUNCS = {
    "is_pow2": lambda x: isinstance(x, int) and not isinstance(x, bool) and x > 0 and (x & (x - 1)) == 0,
    "log2": lambda x: int(math.log2(x)) if isinstance(x, int) and not isinstance(x, bool) and x > 0 else -1,
    "min": min,
    "max": max,
}

_ALLOWED_NODES = (
    ast.Expression,
    ast.BoolOp, ast.And, ast.Or,
    ast.UnaryOp, ast.Not, ast.USub, ast.UAdd, ast.Invert,
    ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod,
    ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift,
    ast.Compare, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
    ast.List, ast.Tuple, ast.Set, ast.Load,
    ast.Name, ast.Constant, ast.Call,
)


def parse_safe_expr(expr: str) -> tuple[ast.Expression, set[str]]:
    """Parse constraint expression with strict AST whitelist and return referenced names."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise Bad(f"XR-PARAM-001 invalid constraint expression {expr!r}: {exc.msg}") from exc
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise Bad(f"XR-PARAM-001 forbidden syntax {type(node).__name__} in expression {expr!r}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_FUNCS:
                raise Bad(f"XR-PARAM-001 forbidden call in expression {expr!r}")
            if node.keywords:
                raise Bad(f"XR-PARAM-001 keyword arguments forbidden in expression {expr!r}")
        elif isinstance(node, ast.Name):
            if node.id not in _ALLOWED_FUNCS:
                names.add(node.id)
    return tree, names


def eval_safe_expr(node: ast.AST, env: Mapping[str, Any]) -> Any:
    """Evaluate a pre-validated AST node against a flat knob dictionary."""
    if isinstance(node, ast.Expression):
        return eval_safe_expr(node.body, env)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        raise Bad(f"XR-PARAM-001 unknown knob {node.id!r} in constraint expression")
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        vals = [eval_safe_expr(e, env) for e in node.elts]
        return set(vals) if isinstance(node, ast.Set) else tuple(vals)
    if isinstance(node, ast.UnaryOp):
        v = eval_safe_expr(node.operand, env)
        if isinstance(node.op, ast.Not):
            return not v
        if isinstance(node.op, ast.USub):
            return -v
        if isinstance(node.op, ast.UAdd):
            return +v
        if isinstance(node.op, ast.Invert):
            return ~v
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(eval_safe_expr(v, env) for v in node.values)
        if isinstance(node.op, ast.Or):
            return any(eval_safe_expr(v, env) for v in node.values)
    if isinstance(node, ast.BinOp):
        a = eval_safe_expr(node.left, env)
        b = eval_safe_expr(node.right, env)
        if isinstance(node.op, ast.Add):
            return a + b
        if isinstance(node.op, ast.Sub):
            return a - b
        if isinstance(node.op, ast.Mult):
            return a * b
        if isinstance(node.op, ast.FloorDiv):
            return a // b
        if isinstance(node.op, ast.Mod):
            return a % b
        if isinstance(node.op, ast.BitAnd):
            return a & b
        if isinstance(node.op, ast.BitOr):
            return a | b
        if isinstance(node.op, ast.BitXor):
            return a ^ b
        if isinstance(node.op, ast.LShift):
            return a << b
        if isinstance(node.op, ast.RShift):
            return a >> b
    if isinstance(node, ast.Compare):
        left = eval_safe_expr(node.left, env)
        for op, comp in zip(node.ops, node.comparators):
            right = eval_safe_expr(comp, env)
            ok = (
                (left == right and isinstance(left, bool) == isinstance(right, bool))
                if isinstance(op, ast.Eq)
                else (left != right or isinstance(left, bool) != isinstance(right, bool))
                if isinstance(op, ast.NotEq)
                else left < right
                if isinstance(op, ast.Lt)
                else left <= right
                if isinstance(op, ast.LtE)
                else left > right
                if isinstance(op, ast.Gt)
                else left >= right
                if isinstance(op, ast.GtE)
                else (left in right)
                if isinstance(op, ast.In)
                else (left not in right)
            )
            if not ok:
                return False
            left = right
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fn = _ALLOWED_FUNCS[node.func.id]
        args = [eval_safe_expr(a, env) for a in node.args]
        return fn(*args)
    raise Bad(f"XR-PARAM-001 unsupported AST node {type(node).__name__}")


def validate_constraints(
    pkg_path: Any,
    raw: list | None,
    knobs: Mapping[str, dict],
    inst_names: set[str] | None = None,
) -> list[dict]:
    """Validate syntax and knob references for every constraint entry."""
    out: list[dict] = []
    insts = inst_names or set()
    for i, c in enumerate(raw or []):
        if not isinstance(c, dict):
            raise Bad(f"XR-PARAM-001 {pkg_path}: constraints[{i}] must be a mapping")
        extra = set(c) - {"when", "then", "expr", "msg", "why"}
        if extra:
            raise Bad(f"XR-PARAM-001 {pkg_path}: constraints[{i}] unknown keys {sorted(extra)}")
        if "then" not in c and "expr" not in c:
            raise Bad(f"XR-PARAM-001 {pkg_path}: constraints[{i}] must specify 'then' or 'expr'")
        when = c.get("when") or {}
        if not isinstance(when, dict):
            raise Bad(f"XR-PARAM-001 {pkg_path}: constraints[{i}].when must be a mapping")
        for k in when:
            head, dot, _ = str(k).partition(".")
            if dot and head not in insts:
                raise Bad(f"XR-PARAM-001 {pkg_path}: constraints[{i}].when references unknown instance {head!r}")
            if not dot and k not in knobs:
                raise Bad(f"XR-PARAM-001 {pkg_path}: constraints[{i}].when references unknown knob {k!r}")
        if "then" in c:
            then = c["then"]
            if not isinstance(then, dict) or not then:
                raise Bad(f"XR-PARAM-001 {pkg_path}: constraints[{i}].then must be a non-empty mapping")
            for k in then:
                head, dot, _ = str(k).partition(".")
                if dot and head not in insts:
                    raise Bad(f"XR-PARAM-001 {pkg_path}: constraints[{i}].then references unknown instance {head!r}")
                if not dot and k not in knobs:
                    raise Bad(f"XR-PARAM-001 {pkg_path}: constraints[{i}].then references unknown knob {k!r}")
        if "expr" in c:
            expr = c["expr"]
            if not isinstance(expr, str) or not expr.strip():
                raise Bad(f"XR-PARAM-001 {pkg_path}: constraints[{i}].expr must be a non-empty string")
            _, names = parse_safe_expr(expr)
            unknown = sorted(n for n in names if n not in knobs)
            if unknown:
                raise Bad(f"XR-PARAM-001 {pkg_path}: constraints[{i}].expr references unknown knob(s) {unknown}")
        out.append(c)
    return out


def check_constraints(constraints: list[dict], vals: Mapping[str, Any]) -> None:
    """Enforce all then-rules and safe-AST expr-rules on resolved knob values."""
    env = {k: getattr(v, "value", v) for k, v in vals.items()}
    for c in constraints:
        when = c.get("when") or {}
        if not match_when(when, vals, missing_ok=True):
            continue
        msg = c.get("msg") or c.get("why")
        if (then := c.get("then")) is not None:
            for k, expected in then.items():
                if k in env and not match_val(env[k], expected):
                    raise Bad(
                        f"XR-PARAM-001 {msg}" if msg
                        else f"XR-PARAM-001 constraint failed: {when} requires {k} in {expected!r}, got {env[k]!r}"
                    )
        if (expr := c.get("expr")) is not None:
            tree, names = parse_safe_expr(expr)
            if not names.issubset(env):
                continue
            if not bool(eval_safe_expr(tree, env)):
                raise Bad(
                    f"XR-PARAM-001 {msg}" if msg
                    else f"XR-PARAM-001 constraint expression failed: {expr!r} under { {n: env[n] for n in sorted(names)} }"
                )
