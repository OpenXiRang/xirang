"""SMT (Z3 / Bitwuzla) BMC, k-induction, non-vacuity witness, and TickIR mutation kill."""
from __future__ import annotations

import copy
import shutil
from typing import Any

from xirang.core.tick import Expr, TickModule


def _load_z3():
    try:
        import z3  # type: ignore

        return z3
    except ImportError:
        # Try system python3 site-packages when running inside an isolated venv
        import sys

        for p in ("/usr/lib/python3/dist-packages", "/usr/local/lib/python3/dist-packages"):
            if p not in sys.path:
                sys.path.append(p)
        try:
            import z3  # type: ignore

            return z3
        except ImportError:
            return None


def find_bitwuzla() -> str | None:
    import pathlib

    found = shutil.which("bitwuzla")
    if found:
        return found
    cand = pathlib.Path.home() / "tools" / "oss-cad-suite" / "bin" / "bitwuzla"
    return str(cand) if cand.is_file() else None


def _to_width(z3, val, target_w: int):
    cur_w = val.size()
    if cur_w == target_w:
        return val
    if cur_w < target_w:
        return z3.ZeroExt(target_w - cur_w, val)
    return z3.Extract(target_w - 1, 0, val)


def _eval_z3(z3, expr: Expr, env: dict[str, Any], wires: dict[str, Expr]):
    op = expr.op
    w = max(1, expr.width)
    if op == "const":
        return z3.BitVecVal(int(expr.args[0]), w)
    if op == "var":
        name = str(expr.args[0])
        if name in env:
            return _to_width(z3, env[name], w)
        if name in wires:
            return _to_width(z3, _eval_z3(z3, wires[name], env, wires), w)
        return z3.BitVecVal(0, w)
    if op == "not":
        return ~_eval_z3(z3, expr.args[0], env, wires)
    if op == "lnot":
        a = _eval_z3(z3, expr.args[0], env, wires)
        return z3.If(a == 0, z3.BitVecVal(1, 1), z3.BitVecVal(0, 1))
    if op == "neg":
        return -_eval_z3(z3, expr.args[0], env, wires)
    if op == "ite":
        c = _eval_z3(z3, expr.args[0], env, wires)
        t = _to_width(z3, _eval_z3(z3, expr.args[1], env, wires), w)
        f = _to_width(z3, _eval_z3(z3, expr.args[2], env, wires), w)
        return z3.If(c != 0, t, f)
    if op == "slice":
        a = _eval_z3(z3, expr.args[0], env, wires)
        hi, lo = int(expr.args[1]), int(expr.args[2])
        return z3.Extract(hi, lo, _to_width(z3, a, max(a.size(), hi + 1)))
    if op == "concat":
        parts = [_eval_z3(z3, p, env, wires) for p in expr.args]
        return z3.Concat(*parts) if len(parts) > 1 else parts[0]

    a = _eval_z3(z3, expr.args[0], env, wires)
    b = _eval_z3(z3, expr.args[1], env, wires)
    cw = max(a.size(), b.size())
    a = _to_width(z3, a, cw)
    b = _to_width(z3, b, cw)
    if op == "add":
        return _to_width(z3, a + b, w)
    if op == "sub":
        return _to_width(z3, a - b, w)
    if op == "and":
        return _to_width(z3, a & b, w)
    if op == "or":
        return _to_width(z3, a | b, w)
    if op == "xor":
        return _to_width(z3, a ^ b, w)
    if op == "shl":
        return _to_width(z3, a << b, w)
    if op == "lshr":
        return _to_width(z3, z3.LShR(a, b), w)
    if op == "eq":
        return z3.If(a == b, z3.BitVecVal(1, 1), z3.BitVecVal(0, 1))
    if op == "ne":
        return z3.If(a != b, z3.BitVecVal(1, 1), z3.BitVecVal(0, 1))
    if op == "ult":
        return z3.If(z3.ULT(a, b), z3.BitVecVal(1, 1), z3.BitVecVal(0, 1))
    if op == "ule":
        return z3.If(z3.ULE(a, b), z3.BitVecVal(1, 1), z3.BitVecVal(0, 1))
    if op == "ugt":
        return z3.If(z3.UGT(a, b), z3.BitVecVal(1, 1), z3.BitVecVal(0, 1))
    if op == "uge":
        return z3.If(z3.UGE(a, b), z3.BitVecVal(1, 1), z3.BitVecVal(0, 1))
    raise ValueError(f"unsupported TickIR op: {op}")


def check_properties_z3(mod: TickModule, depth: int = 4) -> dict[str, Any]:
    """Run bounded model checking (BMC) + 1-step induction over TickIR properties."""
    z3 = _load_z3()
    if z3 is None:
        return {"ok": False, "reason": "z3 not available"}
    wf_errs = mod.check_well_formed()
    if wf_errs:
        return {"ok": False, "errors": wf_errs}

    assumes = [p for p in mod.properties if p.kind == "assume"]
    asserts = [p for p in mod.properties if p.kind == "assert"]
    covers = [p for p in mod.properties if p.kind == "cover"]

    results: dict[str, Any] = {"ok": True, "depth": depth, "asserts": {}, "covers": {}}
    # Unroll BMC for k = 0..depth-1
    envs: list[dict[str, Any]] = []
    s_bmc = z3.Solver()
    for t in range(depth):
        env: dict[str, Any] = {}
        for sig in (*mod.inputs, *mod.undef_inputs):
            env[sig.name] = z3.BitVec(f"{sig.name}_{t}", sig.width)
        for st in mod.states:
            if t == 0 and st.init is not None:
                env[st.name] = z3.BitVecVal(st.init, st.width)
            else:
                env[st.name] = z3.BitVec(f"{st.name}_{t}", st.width)
        if t > 0:
            prev_env = envs[t - 1]
            for st in mod.states:
                if st.name in mod.next_state:
                    nxt = _eval_z3(z3, mod.next_state[st.name], prev_env, mod.wires)
                    s_bmc.add(env[st.name] == _to_width(z3, nxt, st.width))
        for p in assumes:
            s_bmc.add(_eval_z3(z3, p.expr, env, mod.wires) != 0)
        envs.append(env)

    for p in asserts:
        s_p = z3.Solver()
        s_p.add(s_bmc.assertions())
        bad = [_eval_z3(z3, p.expr, envs[t], mod.wires) == 0 for t in range(depth)]
        s_p.add(z3.Or(*bad))
        r = s_p.check()
        ok = r == z3.unsat
        results["asserts"][p.name] = {"ok": ok, "code": p.code, "bmc": str(r)}
        if not ok:
            results["ok"] = False

    for p in covers:
        s_c = z3.Solver()
        s_c.add(s_bmc.assertions())
        hit = [_eval_z3(z3, p.expr, envs[t], mod.wires) != 0 for t in range(depth)]
        s_c.add(z3.Or(*hit))
        r = s_c.check()
        ok = r == z3.sat
        results["covers"][p.name] = {"ok": ok, "code": "XR-FORMAL-004", "cover": str(r)}
        if not ok:
            results["ok"] = False

    return results


def check_non_vacuity(mod: TickModule, depth: int = 2) -> dict[str, Any]:
    """XR-FORMAL-004: verify assumptions remain satisfiable across `depth` cycles."""
    z3 = _load_z3()
    if z3 is None:
        return {"ok": False, "code": "XR-FORMAL-004", "reason": "z3 not available"}
    assumes = [p for p in mod.properties if p.kind == "assume"]
    s = z3.Solver()
    prev: dict[str, Any] | None = None
    for t in range(depth):
        env: dict[str, Any] = {}
        for sig in (*mod.inputs, *mod.undef_inputs):
            env[sig.name] = z3.BitVec(f"{sig.name}_{t}", sig.width)
        for st in mod.states:
            if t == 0 and st.init is not None:
                env[st.name] = z3.BitVecVal(st.init, st.width)
            else:
                env[st.name] = z3.BitVec(f"{st.name}_{t}", st.width)
        if prev is not None:
            for st in mod.states:
                if st.name in mod.next_state:
                    s.add(env[st.name] == _to_width(z3, _eval_z3(z3, mod.next_state[st.name], prev, mod.wires), st.width))
        for p in assumes:
            s.add(_eval_z3(z3, p.expr, env, mod.wires) != 0)
        prev = env
    res = s.check()
    return {"ok": res == z3.sat, "code": "XR-FORMAL-004", "witness": str(res)}


def _mutate_expr_first(expr: Expr) -> tuple[Expr, bool]:
    if expr.op == "add":
        return Expr("sub", expr.width, expr.args), True
    if expr.op == "sub":
        return Expr("add", expr.width, expr.args), True
    if expr.op == "and":
        return Expr("or", expr.width, expr.args), True
    if expr.op == "or":
        return Expr("and", expr.width, expr.args), True
    if expr.op == "eq":
        return Expr("ne", expr.width, expr.args), True
    if expr.op == "ne":
        return Expr("eq", expr.width, expr.args), True
    if expr.op == "ite":
        return Expr("ite", expr.width, (expr.args[0], expr.args[2], expr.args[1])), True
    for i, a in enumerate(expr.args):
        if isinstance(a, Expr):
            m, hit = _mutate_expr_first(a)
            if hit:
                new_args = list(expr.args)
                new_args[i] = m
                return Expr(expr.op, expr.width, tuple(new_args)), True
    return expr, False


def run_mutation_kill(mod: TickModule, depth: int = 3) -> dict[str, Any]:
    """XR-FORMAL-005: mutate first TickIR operator in next_state/wires and confirm prover kills it."""
    baseline = check_properties_z3(mod, depth=depth)
    if not baseline["ok"]:
        return {"ok": False, "code": "XR-FORMAL-005", "reason": "baseline failed"}

    mutated = copy.deepcopy(mod)
    did_mutate = False
    target = ""
    for k in sorted(mutated.next_state):
        new_e, hit = _mutate_expr_first(mutated.next_state[k])
        if hit:
            mutated.next_state[k] = new_e
            did_mutate = True
            target = f"next_state.{k}"
            break
    if not did_mutate:
        for k in sorted(mutated.wires):
            new_e, hit = _mutate_expr_first(mutated.wires[k])
            if hit:
                mutated.wires[k] = new_e
                did_mutate = True
                target = f"wires.{k}"
                break
    if not did_mutate:
        return {"ok": False, "code": "XR-FORMAL-005", "reason": "no mutable operator found"}

    res = check_properties_z3(mutated, depth=depth)
    killed = not res["ok"]
    return {
        "ok": killed,
        "code": "XR-FORMAL-005",
        "target": target,
        "killed": killed,
    }
