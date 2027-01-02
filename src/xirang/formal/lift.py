"""Lift 11-HDL Yosys RTLIL JSON netlists into typed TickIR (XR-FORMAL-001 / XR-FORMAL-002)."""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import tempfile
from collections import deque
from typing import Any

from xirang.core.tick import Expr, MemArray, Signal, TickModule


def find_yosys() -> str | None:
    found = shutil.which("yosys")
    if found:
        return found
    cand = pathlib.Path.home() / "tools" / "oss-cad-suite" / "bin" / "yosys"
    return str(cand) if cand.is_file() else None


def _param_int(params: dict[str, Any], key: str, default: int = 0) -> int:
    raw = params.get(key)
    if raw is None:
        return default
    if isinstance(raw, int):
        return raw
    s = str(raw).strip()
    if not s:
        return default
    if all(ch in "01xXzZ" for ch in s):
        s_clean = s.lower().replace("x", "0").replace("z", "0")
        return int(s_clean, 2)
    try:
        return int(s, 0)
    except ValueError:
        return default


def _sanitize_ident(raw: str) -> str:
    clean = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in raw.lstrip("$\\"))
    if not clean or clean[0].isdigit():
        clean = f"s_{clean}"
    return clean


def _bit_expr(
    bit: Any,
    bit_to_name: dict[int, tuple[str, int, int]],
    undef_counter: list[int],
    undef_inputs: list[Signal],
) -> Expr:
    if isinstance(bit, str):
        if bit == "0":
            return Expr.const(0, 1)
        if bit == "1":
            return Expr.const(1, 1)
        # XR-FORMAL-002: explicit 4-state X/Z -> fresh UndefIn free input
        undef_counter[0] += 1
        name = f"undef_x_{undef_counter[0]}"
        undef_inputs.append(Signal(name=name, width=1, kind="undef_in"))
        return Expr.var(name, 1)
    if bit in bit_to_name:
        sig_name, width, offset = bit_to_name[bit]
        if width == 1:
            return Expr.var(sig_name, 1)
        return Expr.slice(Expr.var(sig_name, width), offset, offset)
    return Expr.const(0, 1)


def _bus_expr(
    bits: list[Any],
    bit_to_name: dict[int, tuple[str, int, int]],
    undef_counter: list[int],
    undef_inputs: list[Signal],
) -> Expr:
    if not bits:
        return Expr.const(0, 1)
    if all(isinstance(b, str) and b in ("0", "1") for b in bits):
        val = 0
        for i, b in enumerate(bits):
            if b == "1":
                val |= 1 << i
        return Expr.const(val, len(bits))
    if isinstance(bits[0], int) and bits[0] in bit_to_name:
        sig_name, width, offset = bit_to_name[bits[0]]
        if offset == 0 and width == len(bits) and all(
            isinstance(b, int) and bit_to_name.get(b) == (sig_name, width, idx)
            for idx, b in enumerate(bits)
        ):
            return Expr.var(sig_name, width)
        # Contiguous slice fast path
        if all(
            isinstance(b, int) and bit_to_name.get(b) == (sig_name, width, offset + idx)
            for idx, b in enumerate(bits)
        ):
            return Expr.slice(Expr.var(sig_name, width), offset + len(bits) - 1, offset)
    parts = [_bit_expr(b, bit_to_name, undef_counter, undef_inputs) for b in reversed(bits)]
    return parts[0] if len(parts) == 1 else Expr.concat(*parts)


def _ext(expr: Expr, width: int, signed: bool) -> Expr:
    if expr.width == width:
        return expr
    if expr.width > width:
        return Expr.slice(expr, width - 1, 0)
    return Expr.sext(expr, width) if signed else Expr.zext(expr, width)


def _topo_sort_cells(cells: list[tuple[str, dict[str, Any]]]) -> list[tuple[str, dict[str, Any]]]:
    """Topologically order combinational cells by their driver->sink net bit IDs."""
    drivers: dict[int, int] = {}
    for i, (_cn, cell) in enumerate(cells):
        conns = cell.get("connections") or {}
        pdirs = cell.get("port_directions") or {}
        for port, bits in conns.items():
            if pdirs.get(port) == "output" or (not pdirs and port in ("Y", "Q", "RD_DATA")):
                for b in bits:
                    if isinstance(b, int):
                        drivers[b] = i

    adj: dict[int, list[int]] = {i: [] for i in range(len(cells))}
    indeg = [0] * len(cells)
    for i, (_cn, cell) in enumerate(cells):
        conns = cell.get("connections") or {}
        pdirs = cell.get("port_directions") or {}
        seen_pred: set[int] = set()
        for port, bits in conns.items():
            if pdirs.get(port) == "output" or (not pdirs and port in ("Y", "Q", "RD_DATA")):
                continue
            for b in bits:
                if isinstance(b, int) and b in drivers:
                    pred = drivers[b]
                    if pred != i and pred not in seen_pred:
                        seen_pred.add(pred)
                        adj[pred].append(i)
                        indeg[i] += 1

    q = deque(i for i, d in enumerate(indeg) if d == 0)
    order: list[int] = []
    while q:
        u = q.popleft()
        order.append(u)
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)
    if len(order) < len(cells):
        used = set(order)
        order.extend(i for i in range(len(cells)) if i not in used)
    return [cells[i] for i in order]


_SEQ_TYPES = {"$dff", "$dffe", "$sdff", "$sdffe", "$adff", "$adffe", "$dffsr"}
_MEM_TYPES = {"$mem_v2", "$mem"}


def lift_rtlil_json(rtlil: dict[str, Any], top: str | None = None) -> TickModule:
    """Convert Yosys `write_json` RTLIL dict into a closed TickModule (QF_BV / QF_ABV)."""
    modules = rtlil.get("modules") or {}
    if not modules:
        raise ValueError("XR-FORMAL-001: RTLIL JSON contains no modules")
    if top is None:
        top = next(iter(modules))
    if top not in modules:
        raise ValueError(f"XR-FORMAL-001: top module '{top}' not found in RTLIL JSON")
    mod = modules[top]

    inputs: list[Signal] = []
    outputs: list[Signal] = []
    states: list[Signal] = []
    undef_inputs: list[Signal] = []
    memories: list[MemArray] = []
    undef_counter = [0]
    bit_to_name: dict[int, tuple[str, int, int]] = {}
    out_bits_map: dict[str, list[Any]] = {}

    for raw_name, info in sorted((mod.get("ports") or {}).items()):
        bits = info.get("bits") or []
        width = max(1, len(bits))
        direction = info.get("direction", "input")
        if direction == "input":
            inputs.append(Signal(raw_name, width, "input"))
            for idx, b in enumerate(bits):
                if isinstance(b, int):
                    bit_to_name[b] = (raw_name, width, idx)
        elif direction == "output":
            outputs.append(Signal(raw_name, width, "output"))
            out_bits_map[raw_name] = bits

    raw_cells = sorted((mod.get("cells") or {}).items())
    seq_cells: list[tuple[str, dict[str, Any]]] = []
    mem_cells: list[tuple[str, dict[str, Any]]] = []
    comb_cells: list[tuple[str, dict[str, Any]]] = []
    for item in raw_cells:
        ct = item[1].get("type", "")
        if ct in _SEQ_TYPES:
            seq_cells.append(item)
        elif ct in _MEM_TYPES:
            mem_cells.append(item)
        else:
            comb_cells.append(item)

    # Map flip-flop Q bit vectors to deterministic user netnames (two-pass: prefer non-port nets).
    port_names = {s.name for s in (*inputs, *outputs)}
    bits_to_user_net: dict[tuple[Any, ...], str] = {}
    netnames = sorted((mod.get("netnames") or {}).items())
    for nname, ninfo in netnames:
        if ninfo.get("hide_name", 0) or nname.startswith("$") or nname in port_names:
            continue
        nbits = tuple(ninfo.get("bits") or ())
        if nbits and nbits not in bits_to_user_net:
            bits_to_user_net[nbits] = nname
    for nname, ninfo in netnames:
        if ninfo.get("hide_name", 0) or nname.startswith("$"):
            continue
        nbits = tuple(ninfo.get("bits") or ())
        if nbits and nbits not in bits_to_user_net:
            bits_to_user_net[nbits] = nname

    # First pass: register all flip-flop Q outputs and memory read data outputs
    st_names: list[tuple[str, str, dict[str, Any]]] = []
    seen_names: set[str] = {s.name for s in (*inputs, *outputs)}
    for idx_c, (cell_name, cell) in enumerate(seq_cells):
        conns = cell.get("connections") or {}
        q_bits = conns.get("Q") or []
        width = max(1, len(q_bits))
        user_net = bits_to_user_net.get(tuple(q_bits))
        raw_st = _sanitize_ident(user_net if user_net is not None else cell_name)
        st_name = raw_st if raw_st.startswith("st_") else f"st_{raw_st}"
        if st_name in seen_names:
            st_name = f"{st_name}_{idx_c}"
        seen_names.add(st_name)
        params = cell.get("parameters") or {}
        init_val = 0
        if "SRST_VALUE" in params:
            init_val = _param_int(params, "SRST_VALUE", 0)
        elif "ARST_VALUE" in params:
            init_val = _param_int(params, "ARST_VALUE", 0)
        states.append(Signal(st_name, width, "state", init=init_val))
        for idx, b in enumerate(q_bits):
            if isinstance(b, int):
                bit_to_name[b] = (st_name, width, idx)
        st_names.append((st_name, cell_name, cell))

    # Register memory arrays & reserve read-data wire names before combinational lift
    mem_info: list[tuple[str, MemArray, dict[str, Any]]] = []
    for idx_m, (cell_name, cell) in enumerate(mem_cells):
        params = cell.get("parameters") or {}
        mname = f"mem_{_sanitize_ident(cell_name)}"
        if mname in seen_names:
            mname = f"{mname}_{idx_m}"
        seen_names.add(mname)
        abits = max(1, _param_int(params, "ABITS", 1))
        width = max(1, _param_int(params, "WIDTH", 1))
        size = max(1, _param_int(params, "SIZE", 1 << abits))
        memories.append(MemArray(name=mname, addr_width=abits, elem_width=width, depth=size))
        mem_info.append((mname, memories[-1], cell))

    wires: dict[str, Expr] = {}

    # Lift memory read ports first so combinational logic depending on RD_DATA resolves cleanly
    for mname, marr, cell in mem_info:
        conns = cell.get("connections") or {}
        params = cell.get("parameters") or {}
        rd_ports = _param_int(params, "RD_PORTS", 0)
        rd_addr = conns.get("RD_ADDR") or []
        rd_data = conns.get("RD_DATA") or []
        for p in range(rd_ports):
            ab = rd_addr[p * marr.addr_width : (p + 1) * marr.addr_width]
            db = rd_data[p * marr.elem_width : (p + 1) * marr.elem_width]
            w_name = f"w_{mname}_rd_{p}"
            if w_name in seen_names:
                w_name = f"{w_name}_p"
            seen_names.add(w_name)
            addr_e = _bus_expr(ab, bit_to_name, undef_counter, undef_inputs)
            wires[w_name] = Expr.mem_read(mname, addr_e, marr.elem_width)
            for idx, b in enumerate(db):
                if isinstance(b, int):
                    bit_to_name[b] = (w_name, marr.elem_width, idx)

    # Topological combinational cell lowering
    bin_map = {
        "$add": "add",
        "$sub": "sub",
        "$mul": "mul",
        "$div": "udiv",
        "$mod": "umod",
        "$and": "and",
        "$or": "or",
        "$xor": "xor",
        "$xnor": "xnor",
        "$shl": "shl",
        "$sshl": "shl",
        "$shr": "lshr",
        "$shift": "lshr",
        "$shiftx": "lshr",
        "$eq": "eq",
        "$eqx": "eq",
        "$ne": "ne",
        "$nex": "ne",
    }
    cmp_signed_map = {
        "$lt": ("slt", "ult"),
        "$le": ("sle", "ule"),
        "$gt": ("sgt", "ugt"),
        "$ge": ("sge", "uge"),
    }
    un_map = {
        "$not": "not",
        "$logic_not": "lnot",
        "$neg": "neg",
        "$reduce_and": "red_and",
        "$reduce_or": "red_or",
        "$reduce_bool": "red_or",
        "$reduce_xor": "red_xor",
    }

    for idx_w, (cell_name, cell) in enumerate(_topo_sort_cells(comb_cells)):
        ctype = cell.get("type", "")
        conns = cell.get("connections") or {}
        params = cell.get("parameters") or {}
        y_bits = conns.get("Y") or []
        if not y_bits:
            continue
        yw = max(1, len(y_bits))
        w_name = f"w_{_sanitize_ident(cell_name)}"
        if w_name in seen_names:
            w_name = f"{w_name}_{idx_w}"
        seen_names.add(w_name)
        a_signed = bool(_param_int(params, "A_SIGNED", 0))
        b_signed = bool(_param_int(params, "B_SIGNED", 0))

        if ctype == "$pos":
            a = _bus_expr(conns.get("A") or [], bit_to_name, undef_counter, undef_inputs)
            wires[w_name] = _ext(a, yw, a_signed)
        elif ctype in un_map:
            a = _bus_expr(conns.get("A") or [], bit_to_name, undef_counter, undef_inputs)
            if ctype == "$not" or ctype == "$neg":
                a = _ext(a, yw, a_signed)
            wires[w_name] = Expr.unary(un_map[ctype], a, width=yw)
        elif ctype == "$reduce_xnor":
            a = _bus_expr(conns.get("A") or [], bit_to_name, undef_counter, undef_inputs)
            wires[w_name] = Expr.unary("lnot", Expr.unary("red_xor", a, 1), yw)
        elif ctype == "$logic_and":
            a = Expr.unary("red_or", _bus_expr(conns.get("A") or [], bit_to_name, undef_counter, undef_inputs), 1)
            b = Expr.unary("red_or", _bus_expr(conns.get("B") or [], bit_to_name, undef_counter, undef_inputs), 1)
            wires[w_name] = _ext(Expr.binary("and", a, b, 1), yw, False)
        elif ctype == "$logic_or":
            a = Expr.unary("red_or", _bus_expr(conns.get("A") or [], bit_to_name, undef_counter, undef_inputs), 1)
            b = Expr.unary("red_or", _bus_expr(conns.get("B") or [], bit_to_name, undef_counter, undef_inputs), 1)
            wires[w_name] = _ext(Expr.binary("or", a, b, 1), yw, False)
        elif ctype == "$sshr":
            a = _bus_expr(conns.get("A") or [], bit_to_name, undef_counter, undef_inputs)
            b = _bus_expr(conns.get("B") or [], bit_to_name, undef_counter, undef_inputs)
            op = "ashr" if a_signed else "lshr"
            wires[w_name] = _ext(Expr.binary(op, a, b, max(a.width, yw)), yw, a_signed)
        elif ctype in bin_map:
            a = _bus_expr(conns.get("A") or [], bit_to_name, undef_counter, undef_inputs)
            b = _bus_expr(conns.get("B") or [], bit_to_name, undef_counter, undef_inputs)
            op_w = max(a.width, b.width, yw)
            is_cmp = ctype in ("$eq", "$eqx", "$ne", "$nex")
            if is_cmp:
                op_w = max(a.width, b.width)
            ae = _ext(a, op_w, a_signed)
            be = _ext(b, op_w, b_signed)
            wires[w_name] = Expr.binary(bin_map[ctype], ae, be, width=1 if is_cmp else op_w)
            if is_cmp and yw > 1:
                wires[w_name] = Expr.zext(wires[w_name], yw)
            elif not is_cmp and wires[w_name].width != yw:
                wires[w_name] = Expr.slice(wires[w_name], yw - 1, 0)
        elif ctype in cmp_signed_map:
            a = _bus_expr(conns.get("A") or [], bit_to_name, undef_counter, undef_inputs)
            b = _bus_expr(conns.get("B") or [], bit_to_name, undef_counter, undef_inputs)
            op_w = max(a.width, b.width)
            both_s = a_signed and b_signed
            op_name = cmp_signed_map[ctype][0] if both_s else cmp_signed_map[ctype][1]
            ae = _ext(a, op_w, both_s)
            be = _ext(b, op_w, both_s)
            res = Expr.binary(op_name, ae, be, 1)
            wires[w_name] = Expr.zext(res, yw) if yw > 1 else res
        elif ctype == "$mux":
            s = _bus_expr(conns.get("S") or [], bit_to_name, undef_counter, undef_inputs)
            a = _ext(_bus_expr(conns.get("A") or [], bit_to_name, undef_counter, undef_inputs), yw, False)
            b = _ext(_bus_expr(conns.get("B") or [], bit_to_name, undef_counter, undef_inputs), yw, False)
            wires[w_name] = Expr.ite(s, b, a)
        elif ctype == "$pmux":
            s_bits = conns.get("S") or []
            b_bits = conns.get("B") or []
            default_e = _ext(_bus_expr(conns.get("A") or [], bit_to_name, undef_counter, undef_inputs), yw, False)
            acc = default_e
            for s_idx, sb in enumerate(s_bits):
                cond = _bit_expr(sb, bit_to_name, undef_counter, undef_inputs)
                slice_b = b_bits[s_idx * yw : (s_idx + 1) * yw]
                if len(slice_b) < yw:
                    break
                val_e = _ext(_bus_expr(slice_b, bit_to_name, undef_counter, undef_inputs), yw, False)
                acc = Expr.ite(cond, val_e, acc)
            wires[w_name] = acc
        else:
            # Unknown cell falls back to fresh UndefIn (XR-FORMAL-002 sound over-approx)
            undef_counter[0] += 1
            uname = f"undef_cell_{undef_counter[0]}"
            undef_inputs.append(Signal(name=uname, width=yw, kind="undef_in"))
            wires[w_name] = Expr.var(uname, yw)

        for idx, qb in enumerate(y_bits):
            if isinstance(qb, int) and qb not in bit_to_name:
                bit_to_name[qb] = (w_name, yw, idx)

    # Lower flip-flop next_state expressions now that all combinational wires exist
    next_state: dict[str, Expr] = {}
    for st_name, _cell_name, cell in st_names:
        ctype = cell.get("type", "")
        conns = cell.get("connections") or {}
        params = cell.get("parameters") or {}
        width = max(1, len(conns.get("Q") or []))
        d_expr = _ext(_bus_expr(conns.get("D") or [], bit_to_name, undef_counter, undef_inputs), width, False)
        if ctype in ("$sdff", "$sdffe") and "SRST" in conns:
            rst_expr = _bus_expr(conns["SRST"], bit_to_name, undef_counter, undef_inputs)
            rst_pol = _param_int(params, "SRST_POLARITY", 1)
            rst_cond = rst_expr if rst_pol else Expr.unary("lnot", rst_expr, 1)
            init_val = _param_int(params, "SRST_VALUE", 0)
            base = d_expr
            if ctype == "$sdffe" and "EN" in conns:
                en_expr = _bus_expr(conns["EN"], bit_to_name, undef_counter, undef_inputs)
                en_pol = _param_int(params, "EN_POLARITY", 1)
                en_cond = en_expr if en_pol else Expr.unary("lnot", en_expr, 1)
                base = Expr.ite(en_cond, d_expr, Expr.var(st_name, width))
            next_state[st_name] = Expr.ite(rst_cond, Expr.const(init_val, width), base)
        elif ctype in ("$adff", "$adffe") and "ARST" in conns:
            rst_expr = _bus_expr(conns["ARST"], bit_to_name, undef_counter, undef_inputs)
            rst_pol = _param_int(params, "ARST_POLARITY", 1)
            rst_cond = rst_expr if rst_pol else Expr.unary("lnot", rst_expr, 1)
            init_val = _param_int(params, "ARST_VALUE", 0)
            base = d_expr
            if ctype == "$adffe" and "EN" in conns:
                en_expr = _bus_expr(conns["EN"], bit_to_name, undef_counter, undef_inputs)
                en_pol = _param_int(params, "EN_POLARITY", 1)
                en_cond = en_expr if en_pol else Expr.unary("lnot", en_expr, 1)
                base = Expr.ite(en_cond, d_expr, Expr.var(st_name, width))
            next_state[st_name] = Expr.ite(rst_cond, Expr.const(init_val, width), base)
        elif ctype == "$dffe" and "EN" in conns:
            en_expr = _bus_expr(conns["EN"], bit_to_name, undef_counter, undef_inputs)
            en_pol = _param_int(params, "EN_POLARITY", 1)
            en_cond = en_expr if en_pol else Expr.unary("lnot", en_expr, 1)
            next_state[st_name] = Expr.ite(en_cond, d_expr, Expr.var(st_name, width))
        else:
            next_state[st_name] = d_expr

    # Lower memory write ports into next_mem array store chains
    next_mem: dict[str, Expr] = {}
    for mname, marr, cell in mem_info:
        conns = cell.get("connections") or {}
        params = cell.get("parameters") or {}
        wr_ports = _param_int(params, "WR_PORTS", 0)
        wr_addr = conns.get("WR_ADDR") or []
        wr_data = conns.get("WR_DATA") or []
        wr_en = conns.get("WR_EN") or []
        acc = Expr.mem_var(mname, marr.elem_width)
        for p in range(wr_ports):
            ab = wr_addr[p * marr.addr_width : (p + 1) * marr.addr_width]
            db = wr_data[p * marr.elem_width : (p + 1) * marr.elem_width]
            eb = wr_en[p * marr.elem_width : (p + 1) * marr.elem_width]
            if not ab or not db:
                continue
            addr_e = _bus_expr(ab, bit_to_name, undef_counter, undef_inputs)
            data_e = _bus_expr(db, bit_to_name, undef_counter, undef_inputs)
            en_e = Expr.unary("red_or", _bus_expr(eb, bit_to_name, undef_counter, undef_inputs), 1) if eb else Expr.const(1, 1)
            acc = Expr.ite(en_e, Expr.mem_store(acc, addr_e, data_e), acc)
        next_mem[mname] = acc

    output_exprs: dict[str, Expr] = {}
    for out_name, bits in out_bits_map.items():
        output_exprs[out_name] = _bus_expr(bits, bit_to_name, undef_counter, undef_inputs)

    return TickModule(
        name=top,
        inputs=inputs,
        outputs=outputs,
        states=states,
        undef_inputs=undef_inputs,
        memories=memories,
        wires=wires,
        next_state=next_state,
        next_mem=next_mem,
        output_exprs=output_exprs,
        metadata={
            "source": "yosys-rtlil-json",
            "xr_formal_002_undef_count": len(undef_inputs),
            "memory_arrays": len(memories),
        },
    )


def lift_verilog_to_tickir(
    verilog_path: pathlib.Path,
    top: str | None = None,
    *,
    flatten_memories: bool = False,
) -> TickModule:
    """Run Yosys to emit RTLIL JSON and lift into TickIR (QF_BV or QF_ABV)."""
    yosys = find_yosys()
    if not yosys:
        raise RuntimeError("yosys not found on PATH or ~/tools/oss-cad-suite/bin")
    with tempfile.TemporaryDirectory(prefix="xr_lift_") as td:
        json_path = pathlib.Path(td) / "rtlil.json"
        top_cmd = f"hierarchy -top {top}" if top else "hierarchy -auto-top"
        mem_cmd = "memory_map; opt" if flatten_memories else "memory_dff; memory_collect; opt_clean"
        script = (
            f"read_verilog -sv {verilog_path}; {top_cmd}; proc; flatten; opt_expr; "
            f"{mem_cmd}; opt_clean; write_json {json_path}"
        )
        proc = subprocess.run(
            [yosys, "-q", "-p", script],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"yosys lift failed: {proc.stderr.strip() or proc.stdout.strip()}")
        rtlil = json.loads(json_path.read_text(encoding="utf-8"))
    return lift_rtlil_json(rtlil, top=top)
