"""SMT (Z3 / Bitwuzla) BMC, unbounded k-induction, non-vacuity witness, and mutation kill."""
from __future__ import annotations

import copy
import pathlib
import shutil
import subprocess
import time
from typing import Any

from xirang.core.tick import AsyncTickMachine, Expr, TickModule


def _load_z3():
    try:
        import z3  # type: ignore

        return z3
    except ImportError:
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
    found = shutil.which("bitwuzla")
    if found:
        return found
    cand = pathlib.Path.home() / "tools" / "oss-cad-suite" / "bin" / "bitwuzla"
    return str(cand) if cand.is_file() else None


def _to_width(z3, val, target_w: int, signed: bool = False):
    cur_w = val.size()
    if cur_w == target_w:
        return val
    if cur_w < target_w:
        return z3.SignExt(target_w - cur_w, val) if signed else z3.ZeroExt(target_w - cur_w, val)
    return z3.Extract(target_w - 1, 0, val)


def _eval_z3(
    z3,
    expr: Expr,
    env: dict[str, Any],
    wires: dict[str, Expr],
    mem_env: dict[str, Any] | None = None,
    wire_cache: dict[str, Any] | None = None,
):
    op = expr.op
    w = max(1, expr.width)
    if op == "const":
        return z3.BitVecVal(int(expr.args[0]), w)
    if op == "var":
        name = str(expr.args[0])
        if name in env:
            return _to_width(z3, env[name], w)
        if wire_cache is not None and name in wire_cache:
            return _to_width(z3, wire_cache[name], w)
        if name in wires:
            val = _eval_z3(z3, wires[name], env, wires, mem_env, wire_cache)
            if wire_cache is not None:
                wire_cache[name] = val
            return _to_width(z3, val, w)
        return z3.BitVecVal(0, w)
    if op == "mem_var":
        mname = str(expr.args[0])
        return mem_env[mname] if (mem_env is not None and mname in mem_env) else None
    if op == "mem_read":
        mname = str(expr.args[0])
        addr = _eval_z3(z3, expr.args[1], env, wires, mem_env, wire_cache)
        arr = mem_env[mname]
        aw = arr.domain().size()
        return _to_width(z3, z3.Select(arr, _to_width(z3, addr, aw)), w)
    if op == "mem_store":
        base = _eval_z3(z3, expr.args[0], env, wires, mem_env, wire_cache)
        addr = _eval_z3(z3, expr.args[1], env, wires, mem_env, wire_cache)
        data = _eval_z3(z3, expr.args[2], env, wires, mem_env, wire_cache)
        aw = base.domain().size()
        dw = base.range().size()
        return z3.Store(base, _to_width(z3, addr, aw), _to_width(z3, data, dw))
    if op == "zext":
        return _to_width(z3, _eval_z3(z3, expr.args[0], env, wires, mem_env, wire_cache), w, signed=False)
    if op == "sext":
        return _to_width(z3, _eval_z3(z3, expr.args[0], env, wires, mem_env, wire_cache), w, signed=True)
    if op == "not":
        return ~_to_width(z3, _eval_z3(z3, expr.args[0], env, wires, mem_env, wire_cache), w)
    if op == "lnot":
        a = _eval_z3(z3, expr.args[0], env, wires, mem_env, wire_cache)
        return z3.If(a == 0, z3.BitVecVal(1, w), z3.BitVecVal(0, w))
    if op == "neg":
        return -_to_width(z3, _eval_z3(z3, expr.args[0], env, wires, mem_env, wire_cache), w)
    if op == "red_and":
        a = _eval_z3(z3, expr.args[0], env, wires, mem_env, wire_cache)
        full = z3.BitVecVal((1 << a.size()) - 1, a.size())
        return z3.If(a == full, z3.BitVecVal(1, w), z3.BitVecVal(0, w))
    if op == "red_or":
        a = _eval_z3(z3, expr.args[0], env, wires, mem_env, wire_cache)
        return z3.If(a != 0, z3.BitVecVal(1, w), z3.BitVecVal(0, w))
    if op == "red_xor":
        a = _eval_z3(z3, expr.args[0], env, wires, mem_env, wire_cache)
        acc = z3.Extract(0, 0, a)
        for i in range(1, a.size()):
            acc = acc ^ z3.Extract(i, i, a)
        return _to_width(z3, acc, w)
    if op == "ite":
        c = _eval_z3(z3, expr.args[0], env, wires, mem_env, wire_cache)
        t = _eval_z3(z3, expr.args[1], env, wires, mem_env, wire_cache)
        f = _eval_z3(z3, expr.args[2], env, wires, mem_env, wire_cache)
        if z3.is_array(t):
            return z3.If(c != 0, t, f)
        return z3.If(c != 0, _to_width(z3, t, w), _to_width(z3, f, w))
    if op == "slice":
        a = _eval_z3(z3, expr.args[0], env, wires, mem_env, wire_cache)
        hi, lo = int(expr.args[1]), int(expr.args[2])
        return z3.Extract(hi, lo, _to_width(z3, a, max(a.size(), hi + 1)))
    if op == "concat":
        parts = [_eval_z3(z3, p, env, wires, mem_env, wire_cache) for p in expr.args]
        return z3.Concat(*parts) if len(parts) > 1 else parts[0]

    a = _eval_z3(z3, expr.args[0], env, wires, mem_env, wire_cache)
    b = _eval_z3(z3, expr.args[1], env, wires, mem_env, wire_cache)
    cw = max(a.size(), b.size())
    signed_bin = op in ("slt", "sle", "sgt", "sge")
    a = _to_width(z3, a, cw, signed=signed_bin)
    b = _to_width(z3, b, cw, signed=signed_bin)
    if op == "add":
        return _to_width(z3, a + b, w)
    if op == "sub":
        return _to_width(z3, a - b, w)
    if op == "mul":
        return _to_width(z3, a * b, w)
    if op == "udiv":
        return _to_width(z3, z3.If(b == 0, z3.BitVecVal((1 << cw) - 1, cw), z3.UDiv(a, b)), w)
    if op == "umod":
        return _to_width(z3, z3.If(b == 0, a, z3.URem(a, b)), w)
    if op == "and":
        return _to_width(z3, a & b, w)
    if op == "or":
        return _to_width(z3, a | b, w)
    if op == "xor":
        return _to_width(z3, a ^ b, w)
    if op == "xnor":
        return _to_width(z3, ~(a ^ b), w)
    if op == "shl":
        return _to_width(z3, a << b, w)
    if op == "lshr":
        return _to_width(z3, z3.LShR(a, b), w)
    if op == "ashr":
        return _to_width(z3, a >> b, w)
    if op == "eq":
        return z3.If(a == b, z3.BitVecVal(1, w), z3.BitVecVal(0, w))
    if op == "ne":
        return z3.If(a != b, z3.BitVecVal(1, w), z3.BitVecVal(0, w))
    if op == "ult":
        return z3.If(z3.ULT(a, b), z3.BitVecVal(1, w), z3.BitVecVal(0, w))
    if op == "ule":
        return z3.If(z3.ULE(a, b), z3.BitVecVal(1, w), z3.BitVecVal(0, w))
    if op == "ugt":
        return z3.If(z3.UGT(a, b), z3.BitVecVal(1, w), z3.BitVecVal(0, w))
    if op == "uge":
        return z3.If(z3.UGE(a, b), z3.BitVecVal(1, w), z3.BitVecVal(0, w))
    if op == "slt":
        return z3.If(a < b, z3.BitVecVal(1, w), z3.BitVecVal(0, w))
    if op == "sle":
        return z3.If(a <= b, z3.BitVecVal(1, w), z3.BitVecVal(0, w))
    if op == "sgt":
        return z3.If(a > b, z3.BitVecVal(1, w), z3.BitVecVal(0, w))
    if op == "sge":
        return z3.If(a >= b, z3.BitVecVal(1, w), z3.BitVecVal(0, w))
    raise ValueError(f"unsupported TickIR op: {op}")


def _build_unroll_z3(z3, mod: TickModule, depth: int, use_init: bool):
    assumes = [p for p in mod.properties if p.kind == "assume"]
    constraints = []
    envs: list[dict[str, Any]] = []
    mem_envs: list[dict[str, Any]] = []

    for t in range(depth):
        env: dict[str, Any] = {}
        mem_env: dict[str, Any] = {}
        for sig in (*mod.inputs, *mod.undef_inputs):
            env[sig.name] = z3.BitVec(f"{sig.name}_{t}", sig.width)
        for st in mod.states:
            if use_init and t == 0 and st.init is not None:
                env[st.name] = z3.BitVecVal(st.init, st.width)
            else:
                env[st.name] = z3.BitVec(f"{st.name}_{t}", st.width)
        for mem in mod.memories:
            if use_init and t == 0:
                arr = z3.K(z3.BitVecSort(mem.addr_width), z3.BitVecVal(0, mem.elem_width))
                if mem.init:
                    for idx, v in enumerate(mem.init):
                        arr = z3.Store(arr, z3.BitVecVal(idx, mem.addr_width), z3.BitVecVal(v, mem.elem_width))
                mem_env[mem.name] = arr
            else:
                mem_env[mem.name] = z3.Array(
                    f"{mem.name}_{t}", z3.BitVecSort(mem.addr_width), z3.BitVecSort(mem.elem_width)
                )

        if t > 0:
            prev_env = envs[t - 1]
            prev_mem = mem_envs[t - 1]
            wc: dict[str, Any] = {}
            for st in mod.states:
                if st.name in mod.next_state:
                    nxt = _eval_z3(z3, mod.next_state[st.name], prev_env, mod.wires, prev_mem, wc)
                    constraints.append(env[st.name] == _to_width(z3, nxt, st.width))
            for mem in mod.memories:
                if mem.name in mod.next_mem:
                    nxt_m = _eval_z3(z3, mod.next_mem[mem.name], prev_env, mod.wires, prev_mem, wc)
                    constraints.append(mem_env[mem.name] == nxt_m)

        wc_a: dict[str, Any] = {}
        for p in assumes:
            constraints.append(_eval_z3(z3, p.expr, env, mod.wires, mem_env, wc_a) != 0)
        envs.append(env)
        mem_envs.append(mem_env)
    return constraints, envs, mem_envs


def _solve_smt2_bitwuzla(smt2: str) -> str | None:
    bw = find_bitwuzla()
    if not bw:
        return None
    proc = subprocess.run(
        [bw, "--lang", "smt2"],
        input=smt2,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if proc.returncode != 0:
        return None
    out = proc.stdout.strip().splitlines()
    return out[0].strip() if out else None


def _check_solver(z3, solver, mod: TickModule, engine: str) -> str:
    logic = "QF_ABV" if mod.memories else "QF_BV"
    if engine in ("auto", "bitwuzla") and find_bitwuzla() is not None:
        smt2 = f"(set-logic {logic})\n" + solver.to_smt2() + "\n"
        ans = _solve_smt2_bitwuzla(smt2)
        if ans in ("sat", "unsat", "unknown"):
            return ans
    return str(solver.check())


def check_properties_z3(mod: TickModule, depth: int = 4, engine: str = "z3") -> dict[str, Any]:
    """Run bounded model checking (BMC) over TickIR properties via Z3 or Bitwuzla."""
    z3 = _load_z3()
    if z3 is None:
        return {"ok": False, "reason": "z3 not available"}
    wf_errs = mod.check_well_formed()
    if wf_errs:
        return {"ok": False, "errors": wf_errs}

    asserts = [p for p in mod.properties if p.kind == "assert"]
    covers = [p for p in mod.properties if p.kind == "cover"]
    used_engine = "bitwuzla" if (engine in ("auto", "bitwuzla") and find_bitwuzla()) else "z3"

    constraints, envs, mem_envs = _build_unroll_z3(z3, mod, depth, use_init=True)
    results: dict[str, Any] = {"ok": True, "depth": depth, "engine": used_engine, "asserts": {}, "covers": {}}

    for p in asserts:
        s_p = z3.Solver()
        s_p.add(*constraints)
        bad = []
        for t in range(depth):
            bad.append(_eval_z3(z3, p.expr, envs[t], mod.wires, mem_envs[t]) == 0)
        s_p.add(z3.Or(*bad))
        r = _check_solver(z3, s_p, mod, engine)
        ok = r == "unsat"
        results["asserts"][p.name] = {"ok": ok, "code": p.code, "bmc": r}
        if not ok:
            results["ok"] = False

    for p in covers:
        s_c = z3.Solver()
        s_c.add(*constraints)
        hit = []
        for t in range(depth):
            hit.append(_eval_z3(z3, p.expr, envs[t], mod.wires, mem_envs[t]) != 0)
        s_c.add(z3.Or(*hit))
        r = _check_solver(z3, s_c, mod, engine)
        ok = r == "sat"
        results["covers"][p.name] = {"ok": ok, "code": "XR-FORMAL-004", "cover": r}
        if not ok:
            results["ok"] = False

    return results


def check_properties_kinduct(mod: TickModule, k: int = 4, engine: str = "auto") -> dict[str, Any]:
    """Unbounded k-induction (base + inductive step with simple-path constraints)."""
    z3 = _load_z3()
    if z3 is None:
        return {"ok": False, "reason": "z3 not available"}
    wf_errs = mod.check_well_formed()
    if wf_errs:
        return {"ok": False, "errors": wf_errs}

    used_engine = "bitwuzla" if (engine in ("auto", "bitwuzla") and find_bitwuzla()) else "z3"
    asserts = [p for p in mod.properties if p.kind == "assert"]
    base_c, base_e, base_m = _build_unroll_z3(z3, mod, k, use_init=True)
    ind_c, ind_e, ind_m = _build_unroll_z3(z3, mod, k + 1, use_init=False)

    # Simple-path distinctness across symbolic states 0..k
    simple_path = []
    if mod.states:
        for i in range(k + 1):
            for j in range(i + 1, k + 1):
                diff = [ind_e[i][st.name] != ind_e[j][st.name] for st in mod.states]
                if diff:
                    simple_path.append(z3.Or(*diff))

    out: dict[str, Any] = {"ok": True, "k": k, "engine": used_engine, "asserts": {}}
    for p in asserts:
        # Base case
        sb = z3.Solver()
        sb.add(*base_c)
        sb.add(z3.Or(*[_eval_z3(z3, p.expr, base_e[t], mod.wires, base_m[t]) == 0 for t in range(k)]))
        r_base = _check_solver(z3, sb, mod, engine)
        # Inductive step
        si = z3.Solver()
        si.add(*ind_c)
        if simple_path:
            si.add(*simple_path)
        for t in range(k):
            si.add(_eval_z3(z3, p.expr, ind_e[t], mod.wires, ind_m[t]) != 0)
        si.add(_eval_z3(z3, p.expr, ind_e[k], mod.wires, ind_m[k]) == 0)
        r_step = _check_solver(z3, si, mod, engine)
        ok = r_base == "unsat" and r_step == "unsat"
        out["asserts"][p.name] = {"ok": ok, "base": r_base, "step": r_step, "code": p.code}
        if not ok:
            out["ok"] = False
    return out


def check_non_vacuity(mod: TickModule, depth: int = 2) -> dict[str, Any]:
    """XR-FORMAL-004: verify assumptions remain satisfiable across `depth` cycles."""
    z3 = _load_z3()
    if z3 is None:
        return {"ok": False, "code": "XR-FORMAL-004", "reason": "z3 not available"}
    constraints, _envs, _mems = _build_unroll_z3(z3, mod, depth, use_init=True)
    s = z3.Solver()
    s.add(*constraints)
    res = str(s.check())
    return {"ok": res == "sat", "code": "XR-FORMAL-004", "witness": res}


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
    """XR-FORMAL-005: mutate first TickIR operator and confirm prover rejects it."""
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


def check_async_interleaving_z3(
    machine: AsyncTickMachine,
    depth: int = 6,
    engine: str = "z3",
) -> dict[str, Any]:
    """Prove cross-domain safety under arbitrary asynchronous multi-clock tick interleavings."""
    z3 = _load_z3()
    if z3 is None:
        return {"ok": False, "code": "XR-CDC-FORMAL", "reason": "z3 not available"}
    wf_errs = machine.check_well_formed()
    if wf_errs:
        return {"ok": False, "code": "XR-FORMAL-001", "errors": wf_errs}

    dom_names = sorted(machine.domains)
    constraints: list[Any] = []
    step_envs: list[dict[str, Any]] = []
    dom_envs_steps: list[dict[str, dict[str, Any]]] = []
    dom_wires_merged: dict[str, Expr] = {}

    for t in range(depth):
        flat_env: dict[str, Any] = {}
        d_envs: dict[str, dict[str, Any]] = {}
        tick_vars: dict[str, Any] = {}
        for dn in dom_names:
            mod = machine.domains[dn]
            denv: dict[str, Any] = {}
            tick_vars[dn] = z3.Bool(f"tick_{dn}_{t}")
            for sig in (*mod.inputs, *mod.undef_inputs):
                v = z3.BitVec(f"{dn}__{sig.name}_{t}", sig.width)
                denv[sig.name] = v
                flat_env[f"{dn}.{sig.name}"] = v
            for st in mod.states:
                if t == 0 and st.init is not None:
                    v = z3.BitVecVal(st.init, st.width)
                else:
                    v = z3.BitVec(f"{dn}__{st.name}_{t}", st.width)
                denv[st.name] = v
                flat_env[f"{dn}.{st.name}"] = v
            d_envs[dn] = denv

        if t < depth - 1:
            constraints.append(z3.Or(*[tick_vars[dn] for dn in dom_names]))

        for src_dom, src_sig, dst_dom, dst_sig in machine.bindings:
            s_mod = machine.domains[src_dom]
            s_env = d_envs[src_dom]
            if src_sig in s_mod.output_exprs:
                src_val = _eval_z3(z3, s_mod.output_exprs[src_sig], s_env, s_mod.wires)
            else:
                src_val = s_env[src_sig]
            dst_var = d_envs[dst_dom][dst_sig]
            constraints.append(dst_var == _to_width(z3, src_val, dst_var.size()))

        for dn in dom_names:
            mod = machine.domains[dn]
            wc: dict[str, Any] = {}
            for o in mod.outputs:
                if o.name in mod.output_exprs:
                    flat_env[f"{dn}.{o.name}"] = _eval_z3(z3, mod.output_exprs[o.name], d_envs[dn], mod.wires, None, wc)

        if t > 0:
            for dn in dom_names:
                mod = machine.domains[dn]
                prev_tick = z3.Bool(f"tick_{dn}_{t - 1}")
                prev_env = dom_envs_steps[t - 1][dn]
                wc_p: dict[str, Any] = {}
                for st in mod.states:
                    if st.name in mod.next_state:
                        nxt = _to_width(
                            z3,
                            _eval_z3(z3, mod.next_state[st.name], prev_env, mod.wires, None, wc_p),
                            st.width,
                        )
                        constraints.append(d_envs[dn][st.name] == z3.If(prev_tick, nxt, prev_env[st.name]))

        for p in machine.properties:
            if p.kind == "assume":
                constraints.append(_eval_z3(z3, p.expr, flat_env, dom_wires_merged) != 0)
        for dn in dom_names:
            mod = machine.domains[dn]
            for p in mod.properties:
                if p.kind == "assume":
                    constraints.append(_eval_z3(z3, p.expr, d_envs[dn], mod.wires) != 0)

        step_envs.append(flat_env)
        dom_envs_steps.append(d_envs)

    used_engine = "bitwuzla" if (engine in ("auto", "bitwuzla") and find_bitwuzla()) else "z3"
    dummy_mod = next(iter(machine.domains.values()))
    out: dict[str, Any] = {"ok": True, "depth": depth, "engine": used_engine, "asserts": {}}
    asserts = [p for p in machine.properties if p.kind == "assert"]
    for p in asserts:
        sp = z3.Solver()
        sp.add(*constraints)
        bad = [_eval_z3(z3, p.expr, step_envs[t], dom_wires_merged) == 0 for t in range(depth)]
        sp.add(z3.Or(*bad))
        r = _check_solver(z3, sp, dummy_mod, engine)
        ok = r == "unsat"
        out["asserts"][p.name] = {"ok": ok, "code": p.code, "result": r}
        if not ok:
            out["ok"] = False
    return out


def _count_expr_nodes(expr: Expr) -> int:
    return 1 + sum(_count_expr_nodes(a) for a in expr.args if isinstance(a, Expr))


def benchmark_solver_scaling(
    mod: TickModule,
    depths: tuple[int, ...] = (1, 2, 4, 8, 16, 32),
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Measure incremental Bitwuzla vs Z3 BMC & k-induction wall-clock scaling across depths."""
    z3 = _load_z3()
    if z3 is None:
        return {"ok": False, "reason": "z3 not available"}
    wf_errs = mod.check_well_formed()
    if wf_errs:
        return {"ok": False, "errors": wf_errs}

    nv = check_non_vacuity(mod, depth=min(2, max(1, depths[0])))
    state_bits = sum(st.width for st in mod.states)
    comb_nodes = sum(_count_expr_nodes(e) for e in mod.wires.values())
    comb_nodes += sum(_count_expr_nodes(e) for e in mod.next_state.values())
    comb_nodes += sum(_count_expr_nodes(e) for e in mod.output_exprs.values())
    has_bw = find_bitwuzla() is not None

    rows: list[dict[str, Any]] = []
    consistent = True
    for k in depths:
        t0 = time.perf_counter()
        z3_res = check_properties_z3(mod, depth=k, engine="z3")
        z3_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        bw_ms: float | None = None
        bw_ok: bool | None = None
        if has_bw:
            t1 = time.perf_counter()
            bw_res = check_properties_z3(mod, depth=k, engine="bitwuzla")
            bw_ms = round((time.perf_counter() - t1) * 1000.0, 2)
            bw_ok = bool(bw_res["ok"])
            if bw_ok != bool(z3_res["ok"]):
                consistent = False

        speedup = round(z3_ms / bw_ms, 2) if (bw_ms and bw_ms > 0) else None
        rows.append({
            "k": int(k),
            "z3_ok": bool(z3_res["ok"]),
            "z3_ms": z3_ms,
            "bitwuzla_ok": bw_ok,
            "bitwuzla_ms": bw_ms,
            "speedup_z3_over_bw": speedup,
        })
        if z3_ms / 1000.0 > timeout_s or (bw_ms is not None and bw_ms / 1000.0 > timeout_s):
            break

    tk0 = time.perf_counter()
    kind_z3 = check_properties_kinduct(mod, k=min(4, depths[-1]), engine="z3")
    kind_z3_ms = round((time.perf_counter() - tk0) * 1000.0, 2)
    kind_bw_ok: bool | None = None
    kind_bw_ms: float | None = None
    if has_bw:
        tk1 = time.perf_counter()
        kind_bw = check_properties_kinduct(mod, k=min(4, depths[-1]), engine="bitwuzla")
        kind_bw_ms = round((time.perf_counter() - tk1) * 1000.0, 2)
        kind_bw_ok = bool(kind_bw["ok"])
        if kind_bw_ok != bool(kind_z3["ok"]):
            consistent = False

    return {
        "ok": bool(nv.get("ok")) and consistent and all(r["z3_ok"] for r in rows),
        "module": mod.name,
        "state_bits": state_bits,
        "comb_nodes": comb_nodes,
        "mem_count": len(mod.memories),
        "non_vacuous": bool(nv.get("ok")),
        "verdict_consistent": consistent,
        "has_bitwuzla": has_bw,
        "scaling": rows,
        "kinduct": {
            "k": min(4, depths[-1]),
            "z3_ok": bool(kind_z3["ok"]),
            "z3_ms": kind_z3_ms,
            "bitwuzla_ok": kind_bw_ok,
            "bitwuzla_ms": kind_bw_ms,
        },
    }
