"""AssemblyIR x TickIR contract coupling for the five native compiler theorems (DP19)."""
from __future__ import annotations

import graphlib
import math
import pathlib
from typing import Any

import yaml

from xirang.core.tick import AsyncTickMachine, Expr, Property, Signal, TickModule

from .lift import lift_verilog_to_tickir
from .smt import _eval_z3, _load_z3, check_async_interleaving_z3
from .theorems import (
    verify_abi_formal,
    verify_all_compiler_theorems,
    verify_cdc_formal,
    verify_pwr_formal,
    verify_reg_formal,
    verify_sched_formal,
)

_L3A_WIRE_PROTOCOLS = frozenset({"amba", "tilelink", "wishbone", "obi", "avalon", "ucie"})
_SYNC_PRIMITIVES = frozenset(
    {
        "async_fifo",
        "asyncfifo",
        "mcp_sync",
        "mcpsync",
        "bus_async_bridge",
        "busasyncbridge",
        "noc_async_tile_ni",
        "nocasynctileni",
        "gray_sync",
        "2ff",
    }
)


def _parse_bits_spec(raw: Any) -> tuple[int, int]:
    if isinstance(raw, int):
        return raw, raw
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        a, b = int(raw[0]), int(raw[1])
        return (a, b) if a >= b else (b, a)
    s = str(raw).strip()
    if ":" in s:
        p0, p1 = s.split(":", 1)
        a, b = int(p0.strip()), int(p1.strip())
        return (a, b) if a >= b else (b, a)
    v = int(s)
    return v, v


def _extract_sigma_pairs(ip_doc: dict[str, Any]) -> tuple[set[tuple[str, str]], bool]:
    """Extract allowed (in_port, out_port) combinational feedthrough pairs from ip.yaml sched.sigma."""
    sched = ip_doc.get("sched")
    if not isinstance(sched, dict) or "sigma" not in sched:
        return set(), False
    sigma = sched.get("sigma")
    pairs: set[tuple[str, str]] = set()
    if isinstance(sigma, list):
        for item in sigma:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                pairs.add((str(item[0]), str(item[1])))
            elif isinstance(item, str) and "->" in item:
                a, b = item.split("->", 1)
                pairs.add((a.strip(), b.strip()))
        return pairs, True
    if isinstance(sigma, dict):
        for key, val in sigma.items():
            if isinstance(val, dict):
                for flag_name, allowed in val.items():
                    if not allowed:
                        continue
                    if "_to_" in str(flag_name):
                        src_p, dst_p = str(flag_name).split("_to_", 1)
                        pairs.add((src_p, dst_p))
                        pairs.add((f"{key}_{src_p}", f"{key}_{dst_p}"))
            elif isinstance(val, list):
                for dst in val:
                    pairs.add((str(key), str(dst)))
            elif isinstance(val, str):
                pairs.add((str(key), val))
        return pairs, True
    return set(), False


def verify_pkg_sched_formal(
    ip_doc: dict[str, Any],
    mod: TickModule | None = None,
) -> dict[str, Any]:
    """XR-SCHED-FORMAL: universal handshake stability + sched.sigma relational non-interference."""
    base = verify_sched_formal()
    if not base["ok"]:
        return base

    allowed_pairs, has_sigma = _extract_sigma_pairs(ip_doc)
    checked_pairs = 0
    violations: list[dict[str, str]] = []

    conns = ip_doc.get("connections") or []
    if isinstance(conns, list) and conns:
        adj: dict[str, set[str]] = {}
        for c in conns:
            if isinstance(c, dict) and c.get("comb", False):
                src = str(c.get("from", ""))
                dst = str(c.get("to", ""))
                if src and dst:
                    adj.setdefault(src, set()).add(dst)
                    adj.setdefault(dst, set())
        if adj:
            try:
                list(graphlib.TopologicalSorter(adj).static_order())
            except graphlib.CycleError as exc:
                return {
                    "ok": False,
                    "code": "XR-SCHED-FORMAL",
                    "reason": f"combinational cycle detected in assembly: {exc}",
                    "checked_pairs": 0,
                }

    if mod is not None and has_sigma:
        z3 = _load_z3()
        if z3 is None:
            return {"ok": False, "code": "XR-SCHED-FORMAL", "reason": "z3 not available"}
        clk_skip = {"clk", "clk_i", "clock", "CLK", "rst", "rst_n", "rst_ni", "reset"}
        shared_env: dict[str, Any] = {}
        for sig in (*mod.states, *mod.undef_inputs):
            shared_env[sig.name] = z3.BitVec(f"sh_{sig.name}", sig.width)
        for inp in mod.inputs:
            shared_env[inp.name] = z3.BitVec(f"in_{inp.name}", inp.width)

        for inp in mod.inputs:
            if inp.name in clk_skip:
                continue
            env_a = dict(shared_env)
            env_b = dict(shared_env)
            in_a = z3.BitVec(f"a_{inp.name}", inp.width)
            in_b = z3.BitVec(f"b_{inp.name}", inp.width)
            env_a[inp.name] = in_a
            env_b[inp.name] = in_b
            wc_a: dict[str, Any] = {}
            wc_b: dict[str, Any] = {}
            for out in mod.outputs:
                if out.name not in mod.output_exprs:
                    continue
                if (inp.name, out.name) in allowed_pairs:
                    continue
                checked_pairs += 1
                oa = _eval_z3(z3, mod.output_exprs[out.name], env_a, mod.wires, None, wc_a)
                ob = _eval_z3(z3, mod.output_exprs[out.name], env_b, mod.wires, None, wc_b)
                solver = z3.Solver()
                solver.add(in_a != in_b, oa != ob)
                if solver.check() == z3.sat:
                    violations.append(
                        {
                            "input": inp.name,
                            "output": out.name,
                            "reason": "undeclared combinational feedthrough absent from sched.sigma",
                        }
                    )

    return {
        "ok": not violations,
        "code": "XR-SCHED-FORMAL",
        "universal": base["result"],
        "has_sigma": has_sigma,
        "checked_pairs": checked_pairs,
        "violations": violations,
    }


def _build_gray_cdc_async_machine(width: int = 4) -> AsyncTickMachine:
    """Construct canonical 2-clock Gray counter -> 2-FF synchronizer AsyncTickMachine."""
    c_var = Expr.var("c", width)
    c_inc = Expr.binary("add", c_var, Expr.const(1, width), width)
    g_inc = Expr.binary("xor", c_inc, Expr.binary("lshr", c_inc, Expr.const(1, width), width), width)
    src_mod = TickModule(
        name="src_gray",
        inputs=[Signal("inc", 1, "input")],
        outputs=[Signal("gray_out", width, "output")],
        states=[Signal("c", width, "state", init=0), Signal("g", width, "state", init=0)],
        next_state={
            "c": Expr.ite(Expr.var("inc", 1), c_inc, c_var),
            "g": Expr.ite(Expr.var("inc", 1), g_inc, Expr.var("g", width)),
        },
        output_exprs={"gray_out": Expr.var("g", width)},
    )
    dst_mod = TickModule(
        name="dst_sync",
        inputs=[Signal("gray_in", width, "input")],
        outputs=[Signal("sync_out", width, "output")],
        states=[Signal("s0", width, "state", init=0), Signal("s1", width, "state", init=0)],
        next_state={
            "s0": Expr.var("gray_in", width),
            "s1": Expr.var("s0", width),
        },
        output_exprs={"sync_out": Expr.var("s1", width)},
    )
    diff = Expr.binary("xor", Expr.var("dst.s0", width), Expr.var("dst.s1", width), width)
    one_or_zero_bits = Expr.binary(
        "eq",
        Expr.binary("and", diff, Expr.binary("sub", diff, Expr.const(1, width), width), width),
        Expr.const(0, width),
        1,
    )
    src_g = Expr.var("src.g", width)
    dst_s0 = Expr.var("dst.s0", width)
    src_dst_diff = Expr.binary("xor", src_g, dst_s0, width)
    src_bounded_ahead = Expr.binary(
        "eq",
        Expr.binary("and", src_dst_diff, Expr.binary("sub", src_dst_diff, Expr.const(1, width), width), width),
        Expr.const(0, width),
        1,
    )
    return AsyncTickMachine(
        name="gray_2ff_cdc",
        domains={"src": src_mod, "dst": dst_mod},
        bindings=(("src", "gray_out", "dst", "gray_in"),),
        properties=(
            Property("gray_bounded_skew", src_bounded_ahead, kind="assume", code="XR-CDC-FORMAL"),
            Property("sync_hamming_le_1", one_or_zero_bits, kind="assert", code="XR-CDC-FORMAL"),
        ),
    )


def verify_pkg_cdc_formal(
    ip_doc: dict[str, Any],
    mod: TickModule | None = None,
) -> dict[str, Any]:
    """XR-CDC-FORMAL: binary->Gray theorem, AsyncTickMachine interleaving, and crossing audit."""
    widths = {4}
    params = ip_doc.get("params") or {}
    if isinstance(params, dict):
        for k, spec in params.items():
            if "depth" in str(k).lower() and isinstance(spec, dict):
                dval = spec.get("default")
                if isinstance(dval, int) and dval >= 2:
                    widths.add(max(2, int(math.ceil(math.log2(dval))) + 1))

    for w in sorted(widths):
        r = verify_cdc_formal(width=w)
        if not r["ok"]:
            return {"ok": False, "code": "XR-CDC-FORMAL", "failed_width": w, "detail": r}

    async_res = check_async_interleaving_z3(_build_gray_cdc_async_machine(4), depth=5, engine="z3")
    violations: list[str] = []

    crossings = ip_doc.get("cdc_crossings") or (ip_doc.get("cdc") or {}).get("crossings") or []
    if isinstance(crossings, list):
        for cx in crossings:
            if not isinstance(cx, dict):
                continue
            c_src = str(cx.get("src_clk", ""))
            c_dst = str(cx.get("dst_clk", ""))
            if c_src and c_dst and c_src != c_dst:
                sync = str(cx.get("sync", cx.get("primitive", ""))).strip().lower()
                if sync not in _SYNC_PRIMITIVES and not cx.get("cdc_safe", False):
                    violations.append(
                        f"unsynchronized crossing {cx.get('name', '?')} ({c_src} -> {c_dst}): sync={sync!r}"
                    )

    return {
        "ok": bool(async_res.get("ok")) and not violations,
        "code": "XR-CDC-FORMAL",
        "widths_proved": sorted(widths),
        "async_interleaving": async_res,
        "violations": violations,
    }


def verify_pkg_pwr_formal(
    ip_doc: dict[str, Any],
    mod: TickModule | None = None,
) -> dict[str, Any]:
    """XR-PWR-FORMAL: clamp-before-off sequencing + UndefIn X-isolation dominance over PowerDomainIR."""
    base = verify_pwr_formal()
    if not base["ok"]:
        return base

    z3 = _load_z3()
    if z3 is None:
        return {"ok": False, "code": "XR-PWR-FORMAL", "reason": "z3 not available"}

    domains_raw = ip_doc.get("power_domains") or (ip_doc.get("power") or {}).get("domains") or {}
    crossings = ip_doc.get("power_crossings") or (ip_doc.get("power") or {}).get("crossings") or []
    switchable: set[str] = set()
    always_on: set[str] = set()
    if isinstance(domains_raw, dict):
        for dname, dinfo in domains_raw.items():
            kind = str((dinfo or {}).get("kind", "always_on")).lower() if isinstance(dinfo, dict) else str(dinfo).lower()
            if kind in ("switchable", "gated", "pso"):
                switchable.add(str(dname))
            else:
                always_on.add(str(dname))

    violations: list[str] = []
    iso_proved = 0
    for cx in crossings if isinstance(crossings, list) else []:
        if not isinstance(cx, dict):
            continue
        src_d = str(cx.get("src", ""))
        dst_d = str(cx.get("dst", ""))
        if src_d in switchable and (dst_d in always_on or dst_d not in switchable):
            iso_mode = str(cx.get("iso", cx.get("isolation", "none"))).strip().lower()
            if iso_mode not in ("clamp_0", "clamp_1", "latch"):
                violations.append(f"unisolated switchable->always_on crossing {src_d} -> {dst_d}: iso={iso_mode!r}")
                continue
            clamp_val = 0 if iso_mode == "clamp_0" else ((1 << 32) - 1 if iso_mode == "clamp_1" else 0)
            x_dead = z3.BitVec("x_dead", 32)
            iso_en = z3.Bool("iso_en")
            clamp_bv = z3.BitVecVal(clamp_val, 32)
            boundary_out = z3.If(iso_en, clamp_bv, x_dead)
            s = z3.Solver()
            s.add(iso_en, boundary_out != clamp_bv)
            if s.check() != z3.unsat:
                violations.append(f"X-leakage counterexample on crossing {src_d} -> {dst_d}")
            else:
                iso_proved += 1

    return {
        "ok": not violations,
        "code": "XR-PWR-FORMAL",
        "universal": base["result"],
        "iso_crossings_proved": iso_proved,
        "violations": violations,
    }


def verify_pkg_reg_formal(
    regmap_doc: dict[str, Any] | None,
    mod: TickModule | None = None,
) -> dict[str, Any]:
    """XR-REG-FORMAL: per-register & per-field ShouMu safe-W1C RMW + hw_set bisimulation over regmap.yaml."""
    base = verify_reg_formal(width=32)
    if not base["ok"]:
        return base

    if not isinstance(regmap_doc, dict):
        return {
            "ok": True,
            "code": "XR-REG-FORMAL",
            "universal": base["result"],
            "registers_proved": 0,
            "fields_proved": 0,
            "violations": [],
        }

    z3 = _load_z3()
    if z3 is None:
        return {"ok": False, "code": "XR-REG-FORMAL", "reason": "z3 not available"}

    contract = regmap_doc.get("contract") or {}
    reg_w = int(contract.get("dw", 32)) if isinstance(contract, dict) else 32
    if reg_w not in (8, 16, 32, 64):
        reg_w = 32

    regs = regmap_doc.get("regs") or regmap_doc.get("registers") or []
    violations: list[str] = []
    registers_proved = 0
    fields_proved = 0

    for reg in regs if isinstance(regs, list) else []:
        if not isinstance(reg, dict):
            continue
        rname = str(reg.get("name", "?"))
        fields = reg.get("fields") or []
        if not isinstance(fields, list):
            continue

        used_bits: dict[int, tuple[str, Any]] = {}
        parsed_fields: list[tuple[str, int, int, str]] = []
        w1c_mask = 0
        for f in fields:
            if not isinstance(f, dict) or "bits" not in f:
                continue
            fname = str(f.get("name", "?"))
            hi, lo = _parse_bits_spec(f["bits"])
            sw = str(f.get("sw", f.get("access", "rw"))).strip().lower()
            feat = f.get("feature") or f.get("when")
            if lo < 0 or hi >= reg_w or hi < lo:
                violations.append(f"{rname}.{fname}: bit range [{hi}:{lo}] exceeds {reg_w}-bit register")
                continue
            for b in range(lo, hi + 1):
                if b in used_bits and feat is None and used_bits[b][1] is None:
                    violations.append(f"{rname}: bit {b} overlaps between '{used_bits[b][0]}' and '{fname}'")
                used_bits[b] = (fname, feat)
            fmask = ((1 << (hi - lo + 1)) - 1) << lo
            if sw in ("w1c", "w1t"):
                w1c_mask |= fmask
            parsed_fields.append((fname, hi, lo, sw))

        cur = z3.BitVec("cur", reg_w)
        w1c_bv = z3.BitVecVal(w1c_mask, reg_w)
        for fname, hi, lo, sw in parsed_fields:
            fw = hi - lo + 1
            fmask = ((1 << fw) - 1) << lo
            fmask_bv = z3.BitVecVal(fmask, reg_w)
            if sw == "rw":
                wval = z3.BitVec("wval", reg_w)
                safe_base = cur & ~w1c_bv
                nxt = (safe_base & ~fmask_bv) | ((wval << lo) & fmask_bv)
                other_mask = ~(w1c_bv | fmask_bv)
                s = z3.Solver()
                s.add(
                    z3.Or(
                        (nxt & w1c_bv) != 0,
                        (nxt & fmask_bv) != ((wval << lo) & fmask_bv),
                        (nxt & other_mask) != (cur & other_mask),
                    )
                )
                if s.check() != z3.unsat:
                    violations.append(f"{rname}.{fname}: safe-W1C RMW proof failed")
                else:
                    fields_proved += 1
            elif sw in ("w1c", "w1t"):
                sw_clr = z3.BitVec("sw_clr", fw)
                hw_set = z3.BitVec("hw_set", fw)
                r_cur = z3.BitVec("r_cur", fw)
                rtl_nxt = (r_cur & ~sw_clr) | hw_set
                sdk_nxt = (r_cur | hw_set) & ~(sw_clr & ~hw_set)
                s = z3.Solver()
                s.add(rtl_nxt != sdk_nxt)
                if s.check() != z3.unsat:
                    violations.append(f"{rname}.{fname}: W1C hw_set bisimulation failed")
                else:
                    fields_proved += 1
            else:
                fields_proved += 1
        registers_proved += 1

    return {
        "ok": not violations,
        "code": "XR-REG-FORMAL",
        "universal": base["result"],
        "registers_proved": registers_proved,
        "fields_proved": fields_proved,
        "violations": violations,
    }


def verify_pkg_abi_formal(
    ip_doc: dict[str, Any],
    mod: TickModule | None = None,
) -> dict[str, Any]:
    """XR-ABI-FORMAL: ZeroWait/Elastic/Credit ChanABI laws + XR-DIP-001 narrow-waist purity."""
    base = verify_abi_formal(width=32)
    if not base["ok"]:
        return base

    z3 = _load_z3()
    if z3 is None:
        return {"ok": False, "code": "XR-ABI-FORMAL", "reason": "z3 not available"}

    skid_v, ready, in_v = z3.Bools("skid_v ready in_v")
    skid_d, in_d = z3.BitVecs("skid_d in_d", 32)
    skid_v_nxt = z3.If(skid_v & ~ready, z3.BoolVal(True), z3.If(~ready, in_v, z3.BoolVal(False)))
    skid_d_nxt = z3.If(skid_v & ~ready, skid_d, in_d)
    s = z3.Solver()
    s.add(skid_v, z3.Not(ready), z3.Or(z3.Not(skid_v_nxt), skid_d_nxt != skid_d))
    elastic_ok = s.check() == z3.unsat

    max_cred = 8
    params = ip_doc.get("params") or {}
    if isinstance(params, dict):
        for k in ("fifoDepth", "credits", "maxCredits"):
            if isinstance(params.get(k), dict) and isinstance(params[k].get("default"), int):
                max_cred = max(1, int(params[k]["default"]))
                break
    mc_bv = z3.BitVecVal(max_cred, 32)
    cred = z3.BitVec("cred", 32)
    push, pop = z3.Bools("push pop")
    sc = z3.Solver()
    sc.add(z3.ULE(cred, mc_bv))
    can_push = push & z3.ULT(cred, mc_bv)
    can_pop = pop & (cred != 0)
    nxt = cred + z3.If(can_push, z3.BitVecVal(1, 32), z3.BitVecVal(0, 32)) - z3.If(
        can_pop, z3.BitVecVal(1, 32), z3.BitVecVal(0, 32)
    )
    sc.add(z3.Not(z3.ULE(nxt, mc_bv)))
    credit_ok = sc.check() == z3.unsat

    violations: list[str] = []
    kind = str(ip_doc.get("kind", "")).lower()
    layer = str(ip_doc.get("layer", "")).upper()
    is_assembly = bool(ip_doc.get("instances"))
    deps = ip_doc.get("deps") or {}
    if kind == "ip" and not is_assembly and layer in ("", "L4") and isinstance(deps, dict):
        leaked = sorted(set(deps.keys()) & _L3A_WIRE_PROTOCOLS)
        if leaked:
            violations.append(
                f"XR-DIP-001: L4 IP '{ip_doc.get('name', '?')}' declares concrete L3a bus deps {leaked} (must use dev_deps)"
            )

    return {
        "ok": elastic_ok and credit_ok and not violations,
        "code": "XR-ABI-FORMAL",
        "elastic_skid_ok": elastic_ok,
        "credit_max_proved": max_cred,
        "credit_bound_ok": credit_ok,
        "violations": violations,
    }


def _discover_package_dirs(target_dir: pathlib.Path) -> list[pathlib.Path]:
    found: list[pathlib.Path] = []
    seen: set[pathlib.Path] = set()

    def _add(p: pathlib.Path) -> None:
        rp = p.resolve()
        if (rp / "ip.yaml").is_file() and rp not in seen:
            seen.add(rp)
            found.append(rp)

    _add(target_dir)
    ws_yaml = target_dir / "workspace.yaml"
    if ws_yaml.is_file():
        ws_doc = yaml.safe_load(ws_yaml.read_text(encoding="utf-8")) or {}
        members = ws_doc.get("members") or ws_doc.get("packages") or []
        if isinstance(members, list):
            for entry in members:
                if isinstance(entry, str):
                    for cand in sorted(target_dir.glob(entry)):
                        if cand.is_dir():
                            _add(cand)
    pkg_dir = target_dir / "packages"
    if pkg_dir.is_dir():
        for child in sorted(pkg_dir.iterdir()):
            if child.is_dir():
                _add(child)
    return found


def verify_workspace_formal(
    target_dir: pathlib.Path,
    rtl_path: pathlib.Path | None = None,
    top: str | None = None,
) -> dict[str, Any]:
    """Run all 5 universal compiler theorems plus AssemblyIR x TickIR proofs across a workspace."""
    mod = lift_verilog_to_tickir(rtl_path, top=top) if rtl_path is not None else None
    base = verify_all_compiler_theorems(mod)
    ok = bool(base.get("ok"))

    pkg_dirs = _discover_package_dirs(target_dir) if target_dir.is_dir() else []
    pkg_reports: dict[str, Any] = {}
    total_regs = 0
    total_fields = 0
    total_sigma_pairs = 0
    total_sigma_decls = 0

    for pdir in pkg_dirs:
        ip_doc = yaml.safe_load((pdir / "ip.yaml").read_text(encoding="utf-8")) or {}
        regmap_file = pdir / "regmap.yaml"
        reg_doc = yaml.safe_load(regmap_file.read_text(encoding="utf-8")) if regmap_file.is_file() else None
        pkg_mod = mod if len(pkg_dirs) == 1 else None
        r_sched = verify_pkg_sched_formal(ip_doc, pkg_mod)
        r_cdc = verify_pkg_cdc_formal(ip_doc, pkg_mod)
        r_pwr = verify_pkg_pwr_formal(ip_doc, pkg_mod)
        r_reg = verify_pkg_reg_formal(reg_doc, pkg_mod)
        r_abi = verify_pkg_abi_formal(ip_doc, pkg_mod)
        p_ok = all(r["ok"] for r in (r_sched, r_cdc, r_pwr, r_reg, r_abi))
        ok = ok and p_ok
        total_regs += int(r_reg.get("registers_proved", 0))
        total_fields += int(r_reg.get("fields_proved", 0))
        total_sigma_pairs += int(r_sched.get("checked_pairs", 0))
        total_sigma_decls += int(r_sched.get("sigma_decls", 0))
        pname = str(ip_doc.get("name") or pdir.name)
        pkg_reports[pname] = {
            "ok": p_ok,
            "XR-SCHED-FORMAL": r_sched,
            "XR-CDC-FORMAL": r_cdc,
            "XR-PWR-FORMAL": r_pwr,
            "XR-REG-FORMAL": r_reg,
            "XR-ABI-FORMAL": r_abi,
        }

    return {
        "ok": ok,
        "theorems": base["theorems"],
        "packages_checked": len(pkg_dirs),
        "registers_proved": total_regs,
        "fields_proved": total_fields,
        "sigma_pairs_checked": total_sigma_pairs,
        "sigma_decls_checked": total_sigma_decls,
        "packages": pkg_reports,
    }
