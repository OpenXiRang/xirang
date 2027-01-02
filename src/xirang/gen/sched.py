"""OpenXiRang NPU graph partitioner, bank-coloring 3-engine scheduler, and 64-byte image emitter."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import pathlib
from typing import Any

from xirang.core.npu import (
    DMA_GATHER_IDX,
    DMA_LOAD_1D,
    DMA_LOAD_HALO,
    DMA_STORE_1D,
    ENG_DMA,
    ENG_LOOP,
    ENG_PE,
    ENG_VPU,
    FLAG_ACC_CLR,
    FLAG_QUANT,
    FLAG_RELU,
    GEOM_K_STRIPE,
    GEOM_SQUARE,
    GEOM_WIDE_DECODE,
    PE_BFP16,
    PE_DUAL_INT8,
    PE_W4G32,
    VOP_ADD,
    VOP_CAUSAL_MASK,
    VOP_CUSTOM,
    VOP_EXP2,
    VOP_FMA,
    VOP_GATE_SCAN,
    VOP_GELU,
    VOP_HALT,
    VOP_LD,
    VOP_LD2,
    VOP_MUL,
    VOP_RECIP,
    VOP_REDMAX,
    VOP_REDSUM,
    VOP_RELU,
    VOP_RELU6,
    VOP_ROPE,
    VOP_RSQRT,
    VOP_SCALE,
    VOP_SIGMOID,
    VOP_SILU,
    VOP_ST,
    VOP_SUB,
    VOP_TANH,
    CmdPacket,
    GraphIr,
    NpuPresetSpec,
    OpNode,
    VpuInst,
    get_npu_op,
    get_preset,
)

SEG_CMD = 0
SEG_WGT = 1
SEG_ACT = 2
SEG_STAGE_BASE = 3


@dataclasses.dataclass(frozen=True)
class CompileResult:
    preset: str
    image_bytes: bytes
    manifest: dict[str, Any]


def select_geometry(op: OpNode, preset: NpuPresetSpec) -> int:
    """Choose 0-cycle morphable PE geometry directly from operator dimensions."""
    m = int(op.attrs.get("M", preset.rows))
    n = int(op.attrs.get("N", preset.cols))
    k = int(op.attrs.get("K", preset.cols))
    if op.op_type == "QuantMatMulW4" or m <= 4 and m < preset.rows:
        return GEOM_WIDE_DECODE
    if op.attrs.get("geometry") == "wide_decode":
        return GEOM_WIDE_DECODE
    if op.attrs.get("geometry") == "k_stripe" or (k >= 4 * preset.total_macs and m <= 4 and n <= 4):
        return GEOM_K_STRIPE
    return GEOM_SQUARE


def _emit_vpu_prog(op_type: str, attrs: dict[str, Any], imem: list[int]) -> tuple[int, int]:
    """Assemble VPU microprogram into reloadable 256-word IMEM and return (pc, len)."""
    pc = len(imem)
    ins: list[VpuInst] = [VpuInst(VOP_LD, dst=0)]
    if op_type in ("ReLU", "Relu"):
        ins.append(VpuInst(VOP_RELU, dst=1, src0=0))
    elif op_type in ("ReLU6", "Relu6"):
        ins.append(VpuInst(VOP_RELU6, dst=1, src0=0))
    elif op_type in ("SiLU", "Silu"):
        ins.append(VpuInst(VOP_SILU, dst=1, src0=0))
    elif op_type in ("GelU", "Gelu"):
        ins.append(VpuInst(VOP_GELU, dst=1, src0=0))
    elif op_type == "Sigmoid":
        ins.append(VpuInst(VOP_SIGMOID, dst=1, src0=0))
    elif op_type == "Tanh":
        ins.append(VpuInst(VOP_TANH, dst=1, src0=0))
    elif op_type == "Add":
        ins.append(VpuInst(VOP_LD2, dst=2))
        ins.append(VpuInst(VOP_ADD, dst=1, src0=0, src1=2))
    elif op_type == "Sub":
        ins.append(VpuInst(VOP_LD2, dst=2))
        ins.append(VpuInst(VOP_SUB, dst=1, src0=0, src1=2))
    elif op_type == "Mul":
        ins.append(VpuInst(VOP_LD2, dst=2))
        ins.append(VpuInst(VOP_MUL, dst=1, src0=0, src1=2))
    elif op_type == "SwiGLU":
        ins.append(VpuInst(VOP_LD2, dst=2))
        ins.append(VpuInst(VOP_SILU, dst=3, src0=0))
        ins.append(VpuInst(VOP_MUL, dst=1, src0=3, src1=2))
    elif op_type == "RoPE":
        ins.append(VpuInst(VOP_LD2, dst=2))
        ins.append(VpuInst(VOP_ROPE, dst=1, src0=0, src1=2))
    elif op_type in ("RmsNorm", "RMSNorm"):
        ins.append(VpuInst(VOP_MUL, dst=2, src0=0, src1=0))
        ins.append(VpuInst(VOP_REDSUM, dst=3, src0=2))
        ins.append(VpuInst(VOP_RSQRT, dst=4, src0=3))
        ins.append(VpuInst(VOP_MUL, dst=1, src0=0, src1=4))
    elif op_type == "LayerNorm":
        ins.append(VpuInst(VOP_REDSUM, dst=2, src0=0))
        ins.append(VpuInst(VOP_SCALE, dst=2, src0=2, imm16=int(attrs.get("inv_n_q8", 128))))
        ins.append(VpuInst(VOP_SUB, dst=3, src0=0, src1=2))
        ins.append(VpuInst(VOP_MUL, dst=4, src0=3, src1=3))
        ins.append(VpuInst(VOP_REDSUM, dst=5, src0=4))
        ins.append(VpuInst(VOP_RSQRT, dst=6, src0=5))
        ins.append(VpuInst(VOP_MUL, dst=1, src0=3, src1=6))
    elif op_type in ("Softmax", "CausalSoftmax"):
        if op_type == "CausalSoftmax" or attrs.get("causal", False):
            ins.append(VpuInst(VOP_CAUSAL_MASK, dst=0, src0=0, imm16=int(attrs.get("causal_pos", 1))))
        ins.append(VpuInst(VOP_REDMAX, dst=2, src0=0))
        ins.append(VpuInst(VOP_SUB, dst=3, src0=0, src1=2))
        ins.append(VpuInst(VOP_EXP2, dst=4, src0=3))
        ins.append(VpuInst(VOP_REDSUM, dst=5, src0=4))
        ins.append(VpuInst(VOP_RECIP, dst=6, src0=5))
        ins.append(VpuInst(VOP_MUL, dst=1, src0=4, src1=6))
    elif op_type == "MambaScan":
        ins.append(VpuInst(VOP_LD2, dst=2))
        ins.append(VpuInst(VOP_GATE_SCAN, dst=1, src0=0, src1=2, src2=0, imm16=int(attrs.get("x_q8", 256))))
    elif op_type == "Custom":
        ins.append(VpuInst(VOP_CUSTOM, dst=1, src0=0, imm16=int(attrs.get("imm16", 0))))
    else:
        ins.append(VpuInst(VOP_FMA, dst=1, src0=0, src1=0, src2=0))
    ins.append(VpuInst(VOP_ST, src0=1))
    ins.append(VpuInst(VOP_HALT))
    for u in ins:
        imem.append(u.pack())
    if len(imem) > 256:
        raise ValueError(f"VPU IMEM overflow: {len(imem)} > 256")
    return pc, len(ins)


def compile_graph(
    graph: GraphIr,
    preset_name: str = "tiny",
    out_dir: pathlib.Path | str | None = None,
) -> CompileResult:
    """Compile a canonical GraphIr into a bank-colored 3-engine 64B command binary and manifest."""
    preset = get_preset(preset_name)
    cmds: list[CmdPacket] = []
    imem: list[int] = []
    geoms_used: set[int] = set()

    # Deterministic SegMmu layout (4-ctx x 256-seg x 16 MiB)
    segments: list[dict[str, Any]] = [
        {"ctx": 0, "seg": SEG_CMD, "pa_base": 0x0000, "valid": True, "ro": True, "role": "cmd_stream"},
        {"ctx": 0, "seg": SEG_WGT, "pa_base": 0x0001, "valid": True, "ro": True, "role": "weights_ro"},
        {"ctx": 0, "seg": SEG_ACT, "pa_base": 0x0002, "valid": True, "ro": False, "role": "act_io_rw"},
    ]

    # Automatic multi-stage partitioner when total working set exceeds half scratchpad
    stage_budget_words = max(16, (preset.spad_bytes // 4) // 2)
    stages: list[dict[str, Any]] = []
    cur_stage_nodes: list[OpNode] = []
    cur_words = 0
    for nd in graph.nodes:
        nd_words = sum(
            graph.tensors[t].words for t in (*nd.inputs, *nd.outputs) if t in graph.tensors
        )
        if cur_stage_nodes and (cur_words + nd_words > stage_budget_words or nd.attrs.get("stage_break")):
            stages.append({"nodes": cur_stage_nodes, "words": cur_words})
            cur_stage_nodes = [nd]
            cur_words = nd_words
        else:
            cur_stage_nodes.append(nd)
            cur_words += nd_words
    if cur_stage_nodes:
        stages.append({"nodes": cur_stage_nodes, "words": cur_words})

    # Reserve zero-copy from_stage segments for multi-stage chaining
    for st_idx in range(1, len(stages)):
        seg_id = SEG_STAGE_BASE + st_idx - 1
        segments.append({
            "ctx": 0,
            "seg": seg_id,
            "pa_base": seg_id,
            "valid": True,
            "ro": False,
            "role": f"stage_{st_idx - 1}_to_{st_idx}_zerocopy",
        })

    # Identify cross-stage output tensors stored into zero-copy SEG_STAGE_BASE + st_idx
    stage_out_va: dict[str, int] = {}
    for st_idx in range(len(stages) - 1):
        st_nodes = stages[st_idx]["nodes"]
        if st_nodes and st_nodes[-1].outputs:
            stage_out_va[st_nodes[-1].outputs[0]] = ((SEG_STAGE_BASE + st_idx) << 24) | 0x0000

    # Assign VA offsets inside SEG_WGT (ro), SEG_ACT (rw), and zero-copy stage segments
    wgt_va: dict[str, int] = {}
    act_va: dict[str, int] = {}
    wgt_cursor = 0x0000
    act_cursor = 0x0000
    for tname, td in graph.tensors.items():
        span = max(64, ((td.words * 4 + 63) // 64) * 64)
        if td.is_weight:
            wgt_va[tname] = (SEG_WGT << 24) | wgt_cursor
            wgt_cursor += span
        elif tname in stage_out_va:
            act_va[tname] = stage_out_va[tname]
        else:
            act_va[tname] = (SEG_ACT << 24) | act_cursor
            act_cursor += span

    # Ping-pong bank allocation:
    # Banks 0,1 = X0,W0; Banks 2,3 = X1,W1; Banks 4,5 = A0,A1 (PE out); Banks 6,7 = V0,V1 (VPU out / Gather idx)
    sig_bit = 0
    tag_id = 1
    stage_meta: list[dict[str, Any]] = []
    tensor_bank: dict[str, int] = {}
    tensor_ready_sig: dict[str, int] = {}

    def next_sig() -> int:
        nonlocal sig_bit
        bit = 1 << (sig_bit % 16)
        sig_bit += 1
        return bit

    def next_tag() -> int:
        nonlocal tag_id
        t = tag_id
        tag_id += 1
        return t

    for st_idx, st in enumerate(stages):
        # Each stage is an independent oxr_npu_submit slice (Task.scala resets tokens := 0 on cmdStart)
        sig_bit = 0
        st_cmd_start = len(cmds)
        in_seg = SEG_ACT if st_idx == 0 else (SEG_STAGE_BASE + st_idx - 1)
        out_seg = SEG_ACT if st_idx == len(stages) - 1 else (SEG_STAGE_BASE + st_idx)
        last_out_bank = 4
        last_out_sig = 0
        last_out_words = preset.total_macs

        for n_idx, nd in enumerate(st["nodes"]):
            pp = n_idx & 1
            x_bank = 0 if pp == 0 else 2
            w_bank = 1 if pp == 0 else 3
            a_bank = 4 if pp == 0 else 5
            v_bank = 6 if pp == 0 else 7

            # Custom user lowering registry hook
            custom_fn = get_npu_op(nd.op_type)
            if custom_fn is not None:
                ctx = {
                    "x_bank": x_bank,
                    "w_bank": w_bank,
                    "a_bank": a_bank,
                    "v_bank": v_bank,
                    "prev_bank": last_out_bank,
                    "imem_pc": len(imem),
                    "prev_sig": last_out_sig,
                    "next_sig": next_sig,
                    "next_tag": next_tag,
                }
                c_cmds, c_imem = custom_fn(nd, preset, ctx)
                cmds.extend(c_cmds)
                imem.extend(c_imem)
                if c_cmds:
                    last_out_sig = c_cmds[-1].sig_mask
                    wb = c_cmds[-1].write_banks
                    last_out_bank = (wb & -wb).bit_length() - 1 if wb else v_bank
                if nd.outputs:
                    tensor_bank[nd.outputs[0]] = last_out_bank
                    tensor_ready_sig[nd.outputs[0]] = last_out_sig
                continue

            if nd.op_type in ("MatMul", "Gemm", "Conv", "QuantMatMulW4", "Bfp16MatMul"):
                geom = select_geometry(nd, preset)
                geoms_used.add(geom)
                prec = PE_W4G32 if nd.op_type == "QuantMatMulW4" else (PE_BFP16 if nd.op_type == "Bfp16MatMul" else PE_DUAL_INT8)
                k_dim = int(nd.attrs.get("K", 32 if prec == PE_W4G32 else 4))
                if prec == PE_W4G32 and (k_dim % 32) != 0:
                    k_dim = ((k_dim + 31) // 32) * 32
                act_name = nd.inputs[0] if nd.inputs else "x"
                wgt_name = nd.inputs[1] if len(nd.inputs) > 1 else "w"

                # Wait on prior producer of activation if resident in scratchpad; else DMA load
                if act_name in tensor_bank:
                    act_b = tensor_bank[act_name]
                    wait_a = tensor_ready_sig[act_name]
                else:
                    act_b = x_bank
                    a_va = act_va.get(act_name, (in_seg << 24))
                    a_words = min(preset.words_per_bank, max(preset.rows, int(nd.attrs.get("act_words", preset.rows * k_dim))))
                    sig_a = next_sig()
                    if nd.op_type == "Conv" and any(int(nd.attrs.get(k, 0)) > 0 for k in ("pad_top", "pad_left")):
                        in_h = int(nd.attrs.get("in_h", 2))
                        in_w = int(nd.attrs.get("in_w", 2))
                        pad_t = int(nd.attrs.get("pad_top", 1))
                        pad_l = int(nd.attrs.get("pad_left", 1))
                        out_h = int(nd.attrs.get("out_h", in_h + 2 * pad_t))
                        out_w = int(nd.attrs.get("out_w", in_w + 2 * pad_l))
                        stride = int(nd.attrs.get("row_stride", in_w))
                        halo_lo = (in_h & 0xFF) | ((in_w & 0xFF) << 8) | ((out_h & 0xFF) << 16) | ((out_w & 0xFF) << 24)
                        halo_hi = (pad_t & 0xF) | ((pad_l & 0xF) << 4) | ((stride & 0xFFFF) << 8)
                        a_words = min(preset.words_per_bank, out_h * out_w)
                        cmds.append(CmdPacket(
                            engine=ENG_DMA, opcode=DMA_LOAD_HALO, tag=next_tag(),
                            read_banks=0, write_banks=1 << act_b, wait_mask=0, sig_mask=sig_a,
                            src_addr=a_va, dst_addr=(act_b << 16) | (a_words << 32),
                            halo_loop=halo_lo | (halo_hi << 32),
                        ))
                    else:
                        cmds.append(CmdPacket(
                            engine=ENG_DMA, opcode=DMA_LOAD_1D, tag=next_tag(),
                            read_banks=0, write_banks=1 << act_b, wait_mask=0, sig_mask=sig_a,
                            src_addr=a_va, dst_addr=(act_b << 16) | (a_words << 32),
                        ))
                    wait_a = sig_a

                # DMA load weights into disjoint w_bank (can overlap with prior VPU!)
                w_va = wgt_va.get(wgt_name, (SEG_WGT << 24))
                w_words = min(
                    preset.words_per_bank,
                    max(preset.cols, int(nd.attrs.get("wgt_words", (preset.cols if geom == GEOM_SQUARE else preset.total_macs) * k_dim))),
                )
                sig_w = next_sig()
                cmds.append(CmdPacket(
                    engine=ENG_DMA, opcode=DMA_LOAD_1D, tag=next_tag(),
                    read_banks=0, write_banks=1 << w_bank, wait_mask=0, sig_mask=sig_w,
                    src_addr=w_va, dst_addr=(w_bank << 16) | (w_words << 32),
                ))

                # Optional hardware 2D Micro-Loop descriptor if tiles > 1
                outer_t = int(nd.attrs.get("loop_outer", 1))
                inner_t = int(nd.attrs.get("loop_inner", 1))
                if outer_t > 1 or inner_t > 1:
                    va_step = int(nd.attrs.get("loop_va_step", 64))
                    spad_step = int(nd.attrs.get("loop_spad_step", 0))
                    loop_word = (
                        (outer_t & 0xFF)
                        | ((inner_t & 0xFF) << 8)
                        | (1 << 16)
                        | ((va_step & 0xFFFF) << 32)
                        | ((spad_step & 0xFFFF) << 48)
                    )
                    cmds.append(CmdPacket(
                        engine=ENG_LOOP, opcode=0, tag=next_tag(),
                        wait_mask=wait_a | sig_w, halo_loop=loop_word,
                    ))

                flags = FLAG_ACC_CLR
                if nd.attrs.get("relu", False):
                    flags |= FLAG_RELU
                if nd.attrs.get("quant_shift", 0):
                    flags |= FLAG_QUANT
                shift = int(nd.attrs.get("quant_shift", 0)) & 0x1F
                scale = int(nd.attrs.get("w4_scale", 1)) & 0xFFFF
                bfp_sh = int(nd.attrs.get("bfp_shift", 0)) & 0xF
                m_dim = int(nd.attrs.get("M", preset.rows))
                n_dim = int(nd.attrs.get("N", preset.cols))
                dims_val = (
                    (m_dim & 0xFFFF)
                    | ((n_dim & 0xFFFF) << 16)
                    | ((k_dim & 0xFFFF) << 32)
                    | ((geom & 0x3) << 48)
                    | (shift << 50)
                )
                sig_pe = next_sig()
                cmds.append(CmdPacket(
                    engine=ENG_PE, opcode=prec, flags=flags, tag=next_tag(),
                    read_banks=(1 << act_b) | (1 << w_bank), write_banks=1 << a_bank,
                    wait_mask=wait_a | sig_w, sig_mask=sig_pe,
                    src_addr=(act_b << 32) | (w_bank << 40),
                    dst_addr=(a_bank << 16),
                    dims=dims_val,
                    quant_vpu=scale | (bfp_sh << 16),
                ))
                last_out_bank = a_bank
                last_out_sig = sig_pe
                last_out_words = 4 if geom == GEOM_K_STRIPE else preset.total_macs
                if nd.outputs:
                    tensor_bank[nd.outputs[0]] = a_bank
                    tensor_ready_sig[nd.outputs[0]] = sig_pe

            elif nd.op_type == "Gather":
                # MoE / sparse embedding IndexedGather
                tbl_va = wgt_va.get(nd.inputs[0], (SEG_WGT << 24)) if nd.inputs else (SEG_WGT << 24)
                idx_va = act_va.get(nd.inputs[1], (in_seg << 24)) if len(nd.inputs) > 1 else (in_seg << 24)
                count = int(nd.attrs.get("count", 2))
                row_words = int(nd.attrs.get("row_words", 2))
                vocab_limit = int(nd.attrs.get("vocab_limit", 16))
                sig_idx = next_sig()
                cmds.append(CmdPacket(
                    engine=ENG_DMA, opcode=DMA_LOAD_1D, tag=next_tag(),
                    read_banks=0, write_banks=1 << v_bank, wait_mask=0, sig_mask=sig_idx,
                    src_addr=idx_va, dst_addr=(v_bank << 16) | (count << 32),
                ))
                sig_gath = next_sig()
                cmds.append(CmdPacket(
                    engine=ENG_DMA, opcode=DMA_GATHER_IDX, tag=next_tag(),
                    read_banks=1 << v_bank, write_banks=1 << x_bank,
                    wait_mask=sig_idx, sig_mask=sig_gath,
                    src_addr=tbl_va,
                    dst_addr=(x_bank << 16) | (v_bank << 24) | (count << 32),
                    halo_loop=(row_words & 0xFFFF) << 40,
                    quant_vpu=vocab_limit,
                ))
                last_out_bank = x_bank
                last_out_sig = sig_gath
                last_out_words = min(preset.words_per_bank, count * row_words)
                if nd.outputs:
                    tensor_bank[nd.outputs[0]] = x_bank
                    tensor_ready_sig[nd.outputs[0]] = sig_gath

            else:
                # Microcoded SIMD VPU operator (RMSNorm, LayerNorm, RoPE, Softmax, CausalSoftmax, SwiGLU, MambaScan, Custom, ...)
                in0 = nd.inputs[0] if nd.inputs else ""
                in1 = nd.inputs[1] if len(nd.inputs) > 1 else ""
                if in0 in tensor_bank:
                    src0_b = tensor_bank[in0]
                    wait_v = tensor_ready_sig[in0]
                else:
                    src0_b = x_bank
                    s0_va = act_va.get(in0, (in_seg << 24))
                    s0_words = min(preset.words_per_bank, max(preset.vpu_lanes, int(nd.attrs.get("vec_len", preset.vpu_lanes))))
                    sig_s0 = next_sig()
                    cmds.append(CmdPacket(
                        engine=ENG_DMA, opcode=DMA_LOAD_1D, tag=next_tag(),
                        read_banks=0, write_banks=1 << src0_b, wait_mask=0, sig_mask=sig_s0,
                        src_addr=s0_va, dst_addr=(src0_b << 16) | (s0_words << 32),
                    ))
                    wait_v = sig_s0

                src1_b = w_bank
                rbanks = 1 << src0_b
                if in1:
                    if in1 in tensor_bank:
                        src1_b = tensor_bank[in1]
                        wait_v |= tensor_ready_sig[in1]
                    else:
                        s1_va = wgt_va.get(in1, act_va.get(in1, (SEG_WGT << 24)))
                        s1_words = min(preset.words_per_bank, max(preset.vpu_lanes, int(nd.attrs.get("vec_len", preset.vpu_lanes))))
                        sig_s1 = next_sig()
                        cmds.append(CmdPacket(
                            engine=ENG_DMA, opcode=DMA_LOAD_1D, tag=next_tag(),
                            read_banks=0, write_banks=1 << src1_b, wait_mask=0, sig_mask=sig_s1,
                            src_addr=s1_va, dst_addr=(src1_b << 16) | (s1_words << 32),
                        ))
                        wait_v |= sig_s1
                    rbanks |= 1 << src1_b

                pc, plen = _emit_vpu_prog(nd.op_type, nd.attrs, imem)
                dst_b = v_bank if v_bank != src0_b else (v_bank ^ 1)
                vec_len = int(nd.attrs.get("vec_len", preset.vpu_lanes))
                sig_v = next_sig()
                cmds.append(CmdPacket(
                    engine=ENG_VPU, opcode=0, tag=next_tag(),
                    read_banks=rbanks, write_banks=1 << dst_b,
                    wait_mask=wait_v, sig_mask=sig_v,
                    src_addr=(src0_b << 32) | (src1_b << 40),
                    dst_addr=(dst_b << 16),
                    quant_vpu=(pc & 0xFF) | ((plen & 0xFF) << 8) | ((vec_len & 0xFFFF) << 16),
                    ext=int(nd.attrs.get("ext", 0)),
                ))
                last_out_bank = dst_b
                last_out_sig = sig_v
                last_out_words = min(preset.words_per_bank, max(preset.vpu_lanes, vec_len))
                if nd.outputs:
                    tensor_bank[nd.outputs[0]] = dst_b
                    tensor_ready_sig[nd.outputs[0]] = sig_v

        # Emit DMA store for stage output (into zero-copy stage segment or final SEG_ACT output)
        out_va = (out_seg << 24) | (0x4000 if st_idx == len(stages) - 1 else 0x0000)
        sig_st = next_sig()
        cmds.append(CmdPacket(
            engine=ENG_DMA, opcode=DMA_STORE_1D, tag=next_tag(),
            read_banks=1 << last_out_bank, write_banks=0,
            wait_mask=last_out_sig, sig_mask=sig_st,
            src_addr=out_va, dst_addr=(last_out_bank << 16) | (last_out_words << 32),
        ))
        stage_meta.append({
            "stage_id": st_idx,
            "from_stage": None if st_idx == 0 else st_idx - 1,
            "in_seg": in_seg,
            "out_seg": out_seg,
            "out_va": out_va,
            "out_pa": (out_seg << 24),
            "cmd_start": st_cmd_start,
            "cmd_count": len(cmds) - st_cmd_start,
            "ops": [n.op_type for n in st["nodes"]],
        })
        # Reset scratchpad residency across stage boundary (intermediate lives in zero-copy out_seg)
        tensor_bank.clear()
        tensor_ready_sig.clear()

    image_bytes = b"".join(c.pack() for c in cmds)
    manifest: dict[str, Any] = {
        "schema": "oxr-npu-manifest-v1",
        "graph": graph.name,
        "preset": preset.name,
        "cmd_count": len(cmds),
        "image_bytes": len(image_bytes),
        "sha256": hashlib.sha256(image_bytes).hexdigest(),
        "geometries_used": sorted(geoms_used),
        "segments": segments,
        "stages": stage_meta,
        "imem": [f"0x{w:016x}" for w in imem],
        "tensors": {
            "weights": {k: f"0x{v:08x}" for k, v in wgt_va.items()},
            "activations": {k: f"0x{v:08x}" for k, v in act_va.items()},
        },
    }

    if out_dir is not None:
        od = pathlib.Path(out_dir)
        od.mkdir(parents=True, exist_ok=True)
        (od / "image.bin").write_bytes(image_bytes)
        (od / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")

    return CompileResult(preset=preset.name, image_bytes=image_bytes, manifest=manifest)
