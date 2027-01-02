"""Tests for XiRang native NPU IR, pure-Python ONNX reader, 3-engine scheduler, non-circular Z3 stream prover, and Lean 4 NpuMorph."""
from __future__ import annotations

import pathlib
import subprocess

import pytest

from xirang.cli import main as cli_main
from xirang.core.npu import (
    DMA_STORE_1D,
    ENG_PE,
    PE_W4G32,
    CmdPacket,
    GraphIr,
    OpNode,
    TensorDef,
    VpuInst,
    register_npu_op,
)
from xirang.formal.lean4 import emit_npu_morph_lean, find_lake
from xirang.formal.stream import verify_npu_stream
from xirang.gen.onnx import decode_onnx, encode_onnx, load_graph
from xirang.gen.sched import compile_graph


def _sample_vit_graph() -> GraphIr:
    return GraphIr(
        name="vit_block",
        tensors={
            "x": TensorDef("x", (4, 4), "int8", False),
            "wq": TensorDef("wq", (4, 4), "int8", True),
            "cos_sin": TensorDef("cos_sin", (4,), "int32", True),
            "q": TensorDef("q", (4, 4), "int32", False),
            "q_rope": TensorDef("q_rope", (4, 4), "int32", False),
            "attn": TensorDef("attn", (4, 4), "int32", False),
            "y": TensorDef("y", (4, 4), "int32", False),
        },
        nodes=(
            OpNode("proj_q", "MatMul", ("x", "wq"), ("q",), {"M": 4, "N": 4, "K": 4}),
            OpNode("rope", "RoPE", ("q", "cos_sin"), ("q_rope",), {"vec_len": 2}),
            OpNode("softmax", "CausalSoftmax", ("q_rope",), ("attn",), {"vec_len": 2, "causal_pos": 1}),
            OpNode("norm", "RmsNorm", ("attn",), ("y",), {"vec_len": 2}),
        ),
        inputs=("x",),
        outputs=("y",),
    )


def test_onnx_protobuf_wire_roundtrip_and_compile(tmp_path: pathlib.Path) -> None:
    g = _sample_vit_graph()
    raw = encode_onnx(g)
    g2 = decode_onnx(raw)
    assert g2.name == "vit_block"
    assert [n.op_type for n in g2.nodes] == ["MatMul", "RoPE", "CausalSoftmax", "RmsNorm"]
    assert g2.tensors["wq"].is_weight is True

    onnx_file = tmp_path / "vit.onnx"
    onnx_file.write_bytes(raw)
    loaded = load_graph(onnx_file)
    res = compile_graph(loaded, "edge", out_dir=tmp_path / "out")
    assert (tmp_path / "out" / "image.bin").is_file()
    assert (tmp_path / "out" / "manifest.json").is_file()
    proof = verify_npu_stream(res.image_bytes, res.manifest, "edge")
    assert proof.passed, f"Z3 stream proof failed: {proof.failures}"
    assert all(v == "PASS" for v in proof.checks.values())


def test_all_four_workloads_and_custom_op_hook_and_multistage() -> None:
    # 1) Conv2D + 2D Halo zero-padding
    g_conv = GraphIr(
        name="conv_halo",
        tensors={
            "img": TensorDef("img", (2, 2), "int8", False),
            "ker": TensorDef("ker", (4, 4), "int8", True),
            "out": TensorDef("out", (4, 4), "int32", False),
        },
        nodes=(OpNode("c0", "Conv", ("img", "ker"), ("out",), {"in_h": 2, "in_w": 2, "pad_top": 1, "pad_left": 1, "relu": True}),),
        inputs=("img",),
        outputs=("out",),
    )
    r1 = compile_graph(g_conv, "tiny")
    assert verify_npu_stream(r1.image_bytes, r1.manifest, "tiny").passed

    # 2) W4g32 M=1 LLM Decode + MoE Gather
    g_llm = GraphIr(
        name="llm_w4_moe",
        tensors={
            "emb": TensorDef("emb", (16, 4), "int8", True),
            "idx": TensorDef("idx", (2,), "int32", False),
            "tok": TensorDef("tok", (2, 4), "int8", False),
            "w4": TensorDef("w4", (32, 8), "int8", True),
            "logits": TensorDef("logits", (1, 8), "int32", False),
        },
        nodes=(
            OpNode("moe_g", "Gather", ("emb", "idx"), ("tok",), {"count": 2, "row_words": 2, "vocab_limit": 16}),
            OpNode("dec", "QuantMatMulW4", ("tok", "w4"), ("logits",), {"M": 1, "N": 8, "K": 32, "w4_scale": 2}),
        ),
        inputs=("idx",),
        outputs=("logits",),
    )
    r2 = compile_graph(g_llm, "medium")
    assert verify_npu_stream(r2.image_bytes, r2.manifest, "medium").passed
    assert 1 in r2.manifest["geometries_used"]  # GEOM_WIDE_DECODE selected automatically

    # 3) Mamba Gated-SSM + @register_npu_op Custom lowering + automatic multi-stage zero-copy spill
    @register_npu_op("OxrTestCustomGain")
    def _lower_gain(node: OpNode, preset, ctx):
        pc = ctx["imem_pc"]
        imem_words = [
            VpuInst(1, dst=0).pack(),
            VpuInst(30, dst=1, src0=0).pack(),
            VpuInst(3, src0=1).pack(),
            VpuInst(31).pack(),
        ]
        sig = ctx["next_sig"]()
        pkt = CmdPacket(
            engine=3, opcode=0, tag=ctx["next_tag"](),
            read_banks=1 << ctx["prev_bank"], write_banks=1 << ctx["v_bank"],
            wait_mask=ctx["prev_sig"], sig_mask=sig,
            src_addr=ctx["prev_bank"] << 32, dst_addr=ctx["v_bank"] << 16,
            quant_vpu=pc | (4 << 8) | (preset.vpu_lanes << 16),
            ext=int(node.attrs.get("gain", 7)),
        )
        return [pkt], imem_words

    g_mamba = GraphIr(
        name="mamba_multistage",
        tensors={
            "x": TensorDef("x", (4, 4), "int8", False),
            "w": TensorDef("w", (4, 4), "int8", True),
            "h0": TensorDef("h0", (4, 4), "int32", False),
            "h1": TensorDef("h1", (4, 4), "int32", False),
            "h2": TensorDef("h2", (4, 4), "int32", False),
            "y": TensorDef("y", (4, 4), "int32", False),
        },
        nodes=(
            OpNode("m0", "MatMul", ("x", "w"), ("h0",), {"M": 4, "N": 4, "K": 4}),
            OpNode("cust", "OxrTestCustomGain", ("h0",), ("h1",), {"gain": 42}),
            OpNode("ssm", "MambaScan", ("h1",), ("h2",), {"stage_break": True, "vec_len": 2}),
            OpNode("act", "SiLU", ("h2",), ("y",), {"vec_len": 2}),
        ),
        inputs=("x",),
        outputs=("y",),
    )
    r3 = compile_graph(g_mamba, "tiny")
    assert len(r3.manifest["stages"]) == 2
    assert r3.manifest["stages"][1]["from_stage"] == 0
    assert verify_npu_stream(r3.image_bytes, r3.manifest, "tiny").passed


def test_z3_stream_prover_rejects_seven_injected_binary_faults() -> None:
    res = compile_graph(_sample_vit_graph(), "tiny")
    base_pkts = [CmdPacket.unpack(res.image_bytes[i : i + 64]) for i in range(0, len(res.image_bytes), 64)]

    # Fault 1: Bad magic header
    f1 = [CmdPacket(**{**base_pkts[0].__dict__, "magic": 0xDEADBEEF})] + base_pkts[1:]
    r1 = verify_npu_stream(b"".join(p.pack() for p in f1), res.manifest, "tiny")
    assert not r1.passed and r1.checks["header_and_tier"] == "FAIL"

    # Fault 2: DMA VA pointing into unmapped segment 0x7F
    f2 = [CmdPacket(**{**base_pkts[0].__dict__, "src_addr": 0x7F000000})] + base_pkts[1:]
    r2 = verify_npu_stream(b"".join(p.pack() for p in f2), res.manifest, "tiny")
    assert not r2.passed and r2.checks["seg_mmu_bounds_and_ro"] == "FAIL"

    # Fault 3: DMA store into read-only weight segment (seg 1 has ro=True!)
    f3 = list(base_pkts)
    f3[-1] = CmdPacket(**{**f3[-1].__dict__, "opcode": DMA_STORE_1D, "src_addr": 0x01000000})
    r3 = verify_npu_stream(b"".join(p.pack() for p in f3), res.manifest, "tiny")
    assert not r3.passed and r3.checks["seg_mmu_bounds_and_ro"] == "FAIL"

    # Fault 4: Concurrent unordered DMA + PE bank collision (drop wait_mask on PE!)
    f4 = list(base_pkts)
    for idx, p in enumerate(f4):
        if p.engine == ENG_PE:
            f4[idx] = CmdPacket(**{**p.__dict__, "wait_mask": 0})
            break
    r4 = verify_npu_stream(b"".join(p.pack() for p in f4), res.manifest, "tiny")
    assert not r4.passed and r4.checks["bank_lease_mutex"] == "FAIL"

    # Fault 5: Scratchpad bank capacity overflow
    f5 = [CmdPacket(**{**base_pkts[0].__dict__, "dst_addr": (0 << 16) | (9999 << 32)})] + base_pkts[1:]
    r5 = verify_npu_stream(b"".join(p.pack() for p in f5), res.manifest, "tiny")
    assert not r5.passed and r5.checks["spad_bounds_and_liveness"] == "FAIL"

    # Fault 6: W4g32 misaligned K=17
    f6 = list(base_pkts)
    for idx, p in enumerate(f6):
        if p.engine == ENG_PE:
            f6[idx] = CmdPacket(**{**p.__dict__, "opcode": PE_W4G32, "dims": (4 | (4 << 16) | (17 << 32))})
            break
    r6 = verify_npu_stream(b"".join(p.pack() for p in f6), res.manifest, "tiny")
    assert not r6.passed and r6.checks["header_and_tier"] == "FAIL"

    # Fault 7: Unsatisfied wait_mask deadlock (bit 15 never signaled)
    f7 = [CmdPacket(**{**base_pkts[0].__dict__, "wait_mask": 1 << 15})] + base_pkts[1:]
    r7 = verify_npu_stream(b"".join(p.pack() for p in f7), res.manifest, "tiny")
    assert not r7.passed and r7.checks["scoreboard_deadlock_free"] == "FAIL"


def test_ran_npu_cli_compile_and_verify(tmp_path: pathlib.Path) -> None:
    onnx_in = tmp_path / "model.onnx"
    onnx_in.write_bytes(encode_onnx(_sample_vit_graph()))
    out_dir = tmp_path / "compiled"
    assert cli_main(["npu", "compile", str(onnx_in), "--preset", "edge", "-o", str(out_dir)]) == 0
    assert cli_main(["npu", "verify", str(out_dir / "image.bin"), "--manifest", str(out_dir / "manifest.json")]) == 0


def test_lean4_npu_morph_builds_zero_sorry(tmp_path: pathlib.Path) -> None:
    lean_txt = emit_npu_morph_lean()
    assert "sorry" not in lean_txt
    assert "axiom " not in lean_txt
    lake = find_lake()
    if not lake:
        pytest.skip("lake not installed")
    (tmp_path / "OxrLean").mkdir()
    (tmp_path / "OxrLean" / "NpuMorph.lean").write_text(lean_txt, encoding="utf-8", newline="\n")
    (tmp_path / "OxrLean.lean").write_text("import OxrLean.NpuMorph\n", encoding="utf-8", newline="\n")
    (tmp_path / "lakefile.toml").write_text(
        'name = "oxr_npu_test"\nversion = "0.1.0"\ndefaultTargets = ["OxrLean"]\n\n[[lean_lib]]\nname = "OxrLean"\n',
        encoding="utf-8",
        newline="\n",
    )
    r = subprocess.run([lake, "build", "OxrLean.NpuMorph"], cwd=str(tmp_path), capture_output=True, text=True)
    assert r.returncode == 0, f"lake build failed:\n{r.stdout}\n{r.stderr}"


def test_multistage_zero_copy_compile_and_ro_fault_detection() -> None:
    g = GraphIr(
        name="two_stage_zero_copy",
        tensors={
            "x": TensorDef("x", (4, 4), "int8", False),
            "w": TensorDef("w", (4, 4), "int8", True),
            "h": TensorDef("h", (4, 4), "int32", False),
            "gw": TensorDef("gw", (2,), "int32", True),
            "y": TensorDef("y", (2,), "int32", False),
        },
        nodes=(
            OpNode("mm", "MatMul", ("x", "w"), ("h",), {"M": 4, "N": 4, "K": 2}),
            OpNode("ssm", "MambaScan", ("h", "gw"), ("y",), {"vec_len": 2, "x_q8": 256, "stage_break": True}),
        ),
        inputs=("x",),
        outputs=("y",),
    )
    res = compile_graph(g, "tiny")
    stages = res.manifest["stages"]
    assert len(stages) == 2
    assert stages[0]["out_seg"] == 3
    assert stages[1]["from_stage"] == 0 and stages[1]["in_seg"] == 3
    pkts = [CmdPacket.unpack(res.image_bytes[i : i + 64]) for i in range(0, len(res.image_bytes), 64)]
    st1_first = pkts[stages[1]["cmd_start"]]
    assert st1_first.wait_mask == 0
    assert st1_first.src_addr == 0x03000000
    rep = verify_npu_stream(res.image_bytes, res.manifest, "tiny")
    assert rep.passed, rep.failures

    # Negative fault: Stage 1 writes back into its RO aliased from_stage in_seg=3!
    bad_pkts = list(pkts)
    bad_pkts[-1] = CmdPacket(**{**bad_pkts[-1].__dict__, "opcode": DMA_STORE_1D, "src_addr": 0x03000000})
    bad_rep = verify_npu_stream(b"".join(p.pack() for p in bad_pkts), res.manifest, "tiny")
    assert not bad_rep.passed and bad_rep.checks["seg_mmu_bounds_and_ro"] == "FAIL"
