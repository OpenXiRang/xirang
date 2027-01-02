"""Non-circular Z3 QF_BV binary command-stream verifier (Level 1: zero imports from xirang.gen)."""
from __future__ import annotations

import dataclasses
import shutil
import subprocess
from typing import Any

from xirang.core.npu import (
    DMA_GATHER_IDX,
    DMA_LOAD_HALO,
    DMA_STORE_1D,
    ENG_DMA,
    ENG_LOOP,
    ENG_PE,
    ENG_VPU,
    OXRN_MAGIC,
    PE_W4G32,
    CmdPacket,
    get_preset,
)
from xirang.formal.smt import _load_z3


@dataclasses.dataclass(frozen=True)
class StreamProofReport:
    passed: bool
    preset: str
    cmd_count: int
    solver: str
    checks: dict[str, str]
    failures: list[str]


def _check_smtlib_z3_unsat(script: str) -> tuple[bool, str]:
    """Run an SMT-LIB2 QF_BV query via z3 binary and return (is_unsat, solver_name)."""
    z3_bin = shutil.which("z3")
    if not z3_bin:
        raise RuntimeError("z3 binary not found in PATH")
    res = subprocess.run([z3_bin, "-smt2", "-in"], input=script, text=True, capture_output=True, check=False)
    out = (res.stdout or "").strip().splitlines()
    first = out[0].strip() if out else f"rc={res.returncode}"
    return (first == "unsat", "z3-cli")


def _smt_prove_va_safe(
    base_va: int,
    max_words: int,
    is_write: bool,
    seg_map: dict[int, dict[str, Any]],
    loop_iters: int,
    va_step: int,
    gather_vocab: int,
    gather_stride_bytes: int,
    z3_mod: Any,
) -> tuple[bool, str]:
    """Symbolically prove in Z3 QF_BV that all dynamic VAs hit a valid (and writable if store) segment."""
    valid_segs = [
        seg_id
        for seg_id, info in sorted(seg_map.items())
        if info.get("valid", False) and (not is_write or not info.get("ro", False))
    ]
    if not valid_segs:
        return False, "no valid writable segment available"

    if z3_mod is not None:
        s = z3_mod.Solver()
        it = z3_mod.BitVec("it", 40)
        w = z3_mod.BitVec("w", 40)
        idx = z3_mod.BitVec("idx", 40)
        s.add(z3_mod.ULT(it, max(1, loop_iters)))
        s.add(z3_mod.ULT(w, max(1, max_words)))
        s.add(z3_mod.ULT(idx, max(1, gather_vocab)))
        eff = z3_mod.BitVecVal(base_va & 0xFFFFFFFF, 40) + it * z3_mod.BitVecVal(va_step, 40) + idx * z3_mod.BitVecVal(gather_stride_bytes, 40) + w * z3_mod.BitVecVal(4, 40)
        seg_hi = z3_mod.Extract(39, 24, eff)
        allowed = z3_mod.Or(*[seg_hi == z3_mod.BitVecVal(sid, 16) for sid in valid_segs])
        s.add(z3_mod.Not(allowed))
        return (s.check() == z3_mod.unsat, "z3-py")

    # Pure SMT-LIB2 QF_BV fallback via z3 CLI (works inside any uv venv)
    disj = " ".join(f"(= seg (_ bv{sid} 16))" for sid in valid_segs)
    allowed_expr = disj if len(valid_segs) == 1 else f"(or {disj})"
    script = f"""
(set-logic QF_BV)
(declare-const it (_ BitVec 40))
(declare-const w (_ BitVec 40))
(declare-const idx (_ BitVec 40))
(assert (bvult it (_ bv{max(1, loop_iters)} 40)))
(assert (bvult w (_ bv{max(1, max_words)} 40)))
(assert (bvult idx (_ bv{max(1, gather_vocab)} 40)))
(define-fun eff () (_ BitVec 40)
  (bvadd (_ bv{base_va & 0xFFFFFFFF} 40)
         (bvmul it (_ bv{va_step} 40))
         (bvmul idx (_ bv{gather_stride_bytes} 40))
         (bvmul w (_ bv4 40))))
(define-fun seg () (_ BitVec 16) ((_ extract 39 24) eff))
(assert (not {allowed_expr}))
(check-sat)
"""
    return _check_smtlib_z3_unsat(script)


def _smt_prove_bank_disjoint(
    r_a: int, w_a: int, r_b: int, w_b: int, z3_mod: Any
) -> tuple[bool, str]:
    """Prove via Z3 QF_BV that two unordered concurrent engine leases have 0 RAW/WAR/WAW overlap."""
    if z3_mod is not None:
        s = z3_mod.Solver()
        ra = z3_mod.BitVecVal(r_a & 0xFFFF, 16)
        wa = z3_mod.BitVecVal(w_a & 0xFFFF, 16)
        rb = z3_mod.BitVecVal(r_b & 0xFFFF, 16)
        wb = z3_mod.BitVecVal(w_b & 0xFFFF, 16)
        hazard = z3_mod.Or((wa & (rb | wb)) != 0, (wb & (ra | wa)) != 0)
        s.add(hazard)
        return (s.check() == z3_mod.unsat, "z3-py")

    script = f"""
(set-logic QF_BV)
(define-fun ra () (_ BitVec 16) (_ bv{r_a & 0xFFFF} 16))
(define-fun wa () (_ BitVec 16) (_ bv{w_a & 0xFFFF} 16))
(define-fun rb () (_ BitVec 16) (_ bv{r_b & 0xFFFF} 16))
(define-fun wb () (_ BitVec 16) (_ bv{w_b & 0xFFFF} 16))
(assert (or (not (= (bvand wa (bvor rb wb)) (_ bv0 16)))
            (not (= (bvand wb (bvor ra wa)) (_ bv0 16)))))
(check-sat)
"""
    return _check_smtlib_z3_unsat(script)


def verify_npu_stream(
    image_bytes: bytes,
    manifest: dict[str, Any],
    preset_name: str | None = None,
) -> StreamProofReport:
    """Independently decode raw 64-byte image.bin and prove 5 safety theorems in Z3 QF_BV."""
    pname = preset_name or str(manifest.get("preset", "tiny"))
    preset = get_preset(pname)
    z3_mod = _load_z3()
    solver_used = "z3-py" if z3_mod is not None else "z3-cli"
    failures: list[str] = []
    checks: dict[str, str] = {
        "header_and_tier": "PASS",
        "seg_mmu_bounds_and_ro": "PASS",
        "spad_bounds_and_liveness": "PASS",
        "bank_lease_mutex": "PASS",
        "scoreboard_deadlock_free": "PASS",
    }

    if len(image_bytes) == 0 or (len(image_bytes) % 64) != 0:
        failures.append(f"image length {len(image_bytes)} is not a positive multiple of 64 bytes")
        checks["header_and_tier"] = "FAIL"
        return StreamProofReport(False, pname, 0, solver_used, checks, failures)

    packets = [CmdPacket.unpack(image_bytes[i : i + 64]) for i in range(0, len(image_bytes), 64)]

    # Build SegMmu table for ctx 0 from manifest
    seg_map: dict[int, dict[str, Any]] = {}
    for seg in manifest.get("segments", []):
        if int(seg.get("ctx", 0)) == 0:
            seg_map[int(seg["seg"])] = seg

    # Check 1: Header magic, engine/opcode range, bank mask limit, W4g32 K%32 alignment
    for idx, pkt in enumerate(packets):
        if pkt.magic != OXRN_MAGIC:
            failures.append(f"cmd[{idx}]: bad magic 0x{pkt.magic:08x} != 0x{OXRN_MAGIC:08x}")
            checks["header_and_tier"] = "FAIL"
        if pkt.engine > ENG_LOOP:
            failures.append(f"cmd[{idx}]: invalid engine {pkt.engine}")
            checks["header_and_tier"] = "FAIL"
        used_banks = pkt.read_banks | pkt.write_banks
        if used_banks & (~preset.bank_mask_limit):
            failures.append(f"cmd[{idx}]: bank mask 0x{used_banks:04x} exceeds tier {pname} limit 0x{preset.bank_mask_limit:04x}")
            checks["header_and_tier"] = "FAIL"
        if pkt.engine == ENG_PE and pkt.opcode == PE_W4G32:
            k_dim = (pkt.dims >> 32) & 0xFFFF
            if k_dim == 0 or (k_dim % 32) != 0:
                failures.append(f"cmd[{idx}]: W4g32 K={k_dim} violates group-32 alignment")
                checks["header_and_tier"] = "FAIL"

    # Partition packets into per-stage hardware submission slices
    n = len(packets)
    raw_stages = manifest.get("stages") or []
    if raw_stages:
        stage_slices: list[dict[str, Any]] = []
        cursor = 0
        for st_idx, st in enumerate(raw_stages):
            c_start = int(st.get("cmd_start", cursor))
            c_count = int(st.get("cmd_count", 0))
            if c_start != cursor or c_count <= 0 or c_start + c_count > n:
                failures.append(
                    f"stage[{st_idx}]: invalid slice [{c_start}:{c_start + c_count}) for {n} packets (expected start={cursor})"
                )
                checks["header_and_tier"] = "FAIL"
                continue
            from_st = st.get("from_stage")
            if from_st is not None:
                f_idx = int(from_st)
                if f_idx < 0 or f_idx >= st_idx:
                    failures.append(f"stage[{st_idx}]: invalid from_stage={f_idx}")
                    checks["seg_mmu_bounds_and_ro"] = "FAIL"
                else:
                    in_seg = int(st.get("in_seg", -1))
                    prev_out = int(raw_stages[f_idx].get("out_seg", -2))
                    if in_seg != prev_out:
                        failures.append(
                            f"stage[{st_idx}]: from_stage={f_idx} in_seg={in_seg} != prev out_seg={prev_out}"
                        )
                        checks["seg_mmu_bounds_and_ro"] = "FAIL"
            stage_slices.append(
                {
                    "stage_id": st_idx,
                    "from_stage": from_st,
                    "in_seg": int(st.get("in_seg", 2)),
                    "cmd_start": c_start,
                    "cmd_count": c_count,
                }
            )
            cursor += c_count
        if cursor != n and checks["header_and_tier"] == "PASS":
            failures.append(f"stages cover {cursor} commands, expected {n}")
            checks["header_and_tier"] = "FAIL"
    else:
        stage_slices = [{"stage_id": 0, "from_stage": None, "in_seg": 2, "cmd_start": 0, "cmd_count": n}]

    # Check 2, 3, 4 & 5 per hardware submission stage (matching Task.scala reset on cmdStart & oxr_npu_run_stages RO aliasing)
    for st in stage_slices:
        c_start = int(st["cmd_start"])
        c_end = c_start + int(st["cmd_count"])
        st_pkts = packets[c_start:c_end]
        stage_seg_map = {k: dict(v) for k, v in seg_map.items()}
        if st["from_stage"] is not None:
            in_seg = int(st["in_seg"])
            if in_seg in stage_seg_map:
                stage_seg_map[in_seg]["ro"] = True
            else:
                failures.append(f"stage[{st['stage_id']}]: zero-copy in_seg={in_seg} missing from segments")
                checks["seg_mmu_bounds_and_ro"] = "FAIL"

        live_banks = 0
        loop_rem = 0
        loop_iters = 1
        loop_va_step = 0
        loop_spad_step = 0

        for rel_idx, pkt in enumerate(st_pkts):
            idx = c_start + rel_idx
            if pkt.engine == ENG_LOOP:
                outer = pkt.halo_loop & 0xFF
                inner = (pkt.halo_loop >> 8) & 0xFF
                body_len = (pkt.halo_loop >> 16) & 0xFF
                loop_va_step = (pkt.halo_loop >> 32) & 0xFFFF
                loop_spad_step = (pkt.halo_loop >> 48) & 0xFFFF
                loop_iters = max(1, outer * inner)
                loop_rem = body_len
                continue

            cur_iters = loop_iters if loop_rem > 0 else 1
            cur_va_step = loop_va_step if loop_rem > 0 else 0
            cur_spad_step = loop_spad_step if loop_rem > 0 else 0
            if loop_rem > 0:
                loop_rem -= 1

            # Scratchpad liveness: every read bank must already be live in this stage
            missing_r = pkt.read_banks & (~live_banks)
            if missing_r:
                failures.append(f"cmd[{idx}]: reads uninitialized scratchpad bank mask 0x{missing_r:04x}")
                checks["spad_bounds_and_liveness"] = "FAIL"

            if pkt.engine == ENG_DMA:
                va = pkt.src_addr & 0xFFFFFFFF
                spad_off = pkt.dst_addr & 0xFFFF
                len_words = (pkt.dst_addr >> 32) & 0xFFFF
                is_write = pkt.opcode == DMA_STORE_1D

                if pkt.opcode == DMA_LOAD_HALO:
                    in_h = pkt.halo_loop & 0xFF
                    in_w = (pkt.halo_loop >> 8) & 0xFF
                    out_h = (pkt.halo_loop >> 16) & 0xFF
                    out_w = (pkt.halo_loop >> 24) & 0xFF
                    row_stride = (pkt.halo_loop >> 40) & 0xFFFF
                    spad_span = max(1, out_h * out_w)
                    va_span = max(1, in_h * max(in_w, row_stride))
                    g_vocab, g_stride = 1, 0
                elif pkt.opcode == DMA_GATHER_IDX:
                    row_words = max(1, (pkt.halo_loop >> 40) & 0xFFFF)
                    spad_span = max(1, len_words * row_words)
                    va_span = row_words
                    g_vocab = max(1, pkt.quant_vpu & 0xFFFFFFFF)
                    g_stride = row_words * 4
                else:
                    spad_span = max(1, len_words)
                    va_span = max(1, len_words)
                    g_vocab, g_stride = 1, 0

                max_spad_end = spad_off + (cur_iters - 1) * cur_spad_step + spad_span
                if max_spad_end > preset.words_per_bank:
                    failures.append(
                        f"cmd[{idx}]: scratchpad end {max_spad_end} words exceeds bank capacity {preset.words_per_bank}"
                    )
                    checks["spad_bounds_and_liveness"] = "FAIL"

                ok_va, solver_used = _smt_prove_va_safe(
                    va, va_span, is_write, stage_seg_map, cur_iters, cur_va_step, g_vocab, g_stride, z3_mod
                )
                if not ok_va:
                    failures.append(
                        f"cmd[{idx}]: Z3 QF_BV counterexample for SegMmu VA=0x{va:08x} write={is_write} iters={cur_iters}"
                    )
                    checks["seg_mmu_bounds_and_ro"] = "FAIL"

            live_banks |= pkt.write_banks

        # Check 4 & 5: Per-stage scoreboard DAG deadlock freedom & Z3 concurrent 3-engine bank-lease mutual exclusion
        sn = len(st_pkts)
        sig_producer: dict[int, int] = {}
        reach: list[set[int]] = [set() for _ in range(sn)]

        for rel_idx, pkt in enumerate(st_pkts):
            idx = c_start + rel_idx
            if pkt.wait_mask:
                for bit in range(16):
                    if (pkt.wait_mask >> bit) & 1:
                        if bit not in sig_producer:
                            failures.append(f"cmd[{idx}]: wait_mask bit {bit} has no prior producer (deadlock)")
                            checks["scoreboard_deadlock_free"] = "FAIL"
                        else:
                            prod = sig_producer[bit]
                            reach[rel_idx].add(prod)
                            reach[rel_idx].update(reach[prod])
            # Same-engine commands execute in FIFO program order
            for prev in range(rel_idx - 1, -1, -1):
                if st_pkts[prev].engine == pkt.engine and pkt.engine in (ENG_DMA, ENG_PE, ENG_VPU):
                    reach[rel_idx].add(prev)
                    reach[rel_idx].update(reach[prev])
                    break
            if pkt.sig_mask:
                for bit in range(16):
                    if (pkt.sig_mask >> bit) & 1:
                        sig_producer[bit] = rel_idx

        for i in range(sn):
            pi = st_pkts[i]
            if pi.engine not in (ENG_DMA, ENG_PE, ENG_VPU):
                continue
            for j in range(i + 1, sn):
                pj = st_pkts[j]
                if pj.engine not in (ENG_DMA, ENG_PE, ENG_VPU) or pj.engine == pi.engine:
                    continue
                if i in reach[j] or j in reach[i]:
                    continue
                ok_disj, solver_used = _smt_prove_bank_disjoint(
                    pi.read_banks, pi.write_banks, pj.read_banks, pj.write_banks, z3_mod
                )
                if not ok_disj:
                    failures.append(
                        f"cmd[{c_start + i}](eng={pi.engine}) || cmd[{c_start + j}](eng={pj.engine}): concurrent bank-lease conflict "
                        f"(rA=0x{pi.read_banks:04x},wA=0x{pi.write_banks:04x} vs rB=0x{pj.read_banks:04x},wB=0x{pj.write_banks:04x})"
                    )
                    checks["bank_lease_mutex"] = "FAIL"

    passed = not failures and all(v == "PASS" for v in checks.values())
    return StreamProofReport(
        passed=passed,
        preset=pname,
        cmd_count=n,
        solver=solver_used,
        checks=checks,
        failures=failures,
    )
