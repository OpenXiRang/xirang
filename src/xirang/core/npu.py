"""OpenXiRang native NPU IR, 64-byte OXRN binary command codec, VPU micro-op codec, and open Custom op registry."""
from __future__ import annotations

import dataclasses
import struct
from typing import Any, Callable

OXRN_MAGIC = 0x4F58524E

# Target engines (matches ipaccel/packages/npu/chisel/src/main/scala/npu/isa/Packet.scala)
ENG_NOP = 0
ENG_DMA = 1
ENG_PE = 2
ENG_VPU = 3
ENG_LOOP = 4

# DMA opcodes
DMA_LOAD_1D = 0
DMA_STORE_1D = 1
DMA_LOAD_HALO = 2
DMA_GATHER_IDX = 3

# PE precisions / opcodes
PE_DUAL_INT8 = 0
PE_BFP16 = 1
PE_W4G32 = 2

# PE array morph geometries
GEOM_SQUARE = 0
GEOM_WIDE_DECODE = 1
GEOM_K_STRIPE = 2

# Command flags
FLAG_RELU = 0x01
FLAG_QUANT = 0x02
FLAG_VSTREAM = 0x04
FLAG_ACC_CLR = 0x08
FLAG_DUAL_I8 = 0x10

# VPU 5-bit micro-opcodes
VOP_NOP = 0
VOP_LD = 1
VOP_LD2 = 2
VOP_ST = 3
VOP_ADD = 4
VOP_SUB = 5
VOP_MUL = 6
VOP_FMA = 7
VOP_RELU = 8
VOP_RELU6 = 9
VOP_SILU = 10
VOP_GELU = 11
VOP_SIGMOID = 12
VOP_TANH = 13
VOP_EXP2 = 14
VOP_LOG2 = 15
VOP_RECIP = 16
VOP_RSQRT = 17
VOP_REDSUM = 18
VOP_REDMAX = 19
VOP_REDARGMAX = 20
VOP_ROPE = 21
VOP_SCALE = 22
VOP_CAUSAL_MASK = 23
VOP_GATE_SCAN = 24
VOP_CUSTOM = 30
VOP_HALT = 31

CMD_STRUCT = struct.Struct("<16I")


@dataclasses.dataclass(frozen=True)
class NpuPresetSpec:
    name: str
    tier_id: int
    rows: int
    cols: int
    vpu_lanes: int
    banks: int
    spad_kib: int
    dsp_mode: str
    imem_depth: int = 256
    mmu_contexts: int = 4
    mmu_segments: int = 256

    @property
    def total_macs(self) -> int:
        return self.rows * self.cols

    @property
    def slices(self) -> int:
        return self.rows * (self.cols // 2)

    @property
    def spad_bytes(self) -> int:
        return self.spad_kib * 1024

    @property
    def words_per_bank(self) -> int:
        return self.spad_bytes // (self.banks * 4)

    @property
    def bank_mask_limit(self) -> int:
        return (1 << self.banks) - 1


PRESETS: dict[str, NpuPresetSpec] = {
    "tiny": NpuPresetSpec("tiny", 0, 4, 4, 2, 8, 16, "GenericAsic"),
    "edge": NpuPresetSpec("edge", 1, 8, 8, 4, 16, 64, "Xilinx7_25x18"),
    "medium": NpuPresetSpec("medium", 2, 16, 8, 8, 16, 256, "Xilinx7_25x18"),
    "big": NpuPresetSpec("big", 3, 16, 16, 8, 16, 2048, "UltraScale_27x18"),
}


def get_preset(name: str) -> NpuPresetSpec:
    key = name.strip().lower()
    if key not in PRESETS:
        raise ValueError(f"unknown NPU preset {name!r}; expected one of {sorted(PRESETS)}")
    return PRESETS[key]


@dataclasses.dataclass(frozen=True)
class CmdPacket:
    """Exact 64-byte OpenXiRang NPU command descriptor matching Chisel CmdPacket."""

    engine: int
    opcode: int = 0
    flags: int = 0
    tag: int = 0
    read_banks: int = 0
    write_banks: int = 0
    wait_mask: int = 0
    sig_mask: int = 0
    src_addr: int = 0
    dst_addr: int = 0
    dims: int = 0
    halo_loop: int = 0
    quant_vpu: int = 0
    ext: int = 0
    magic: int = OXRN_MAGIC

    def pack(self) -> bytes:
        w0 = self.magic & 0xFFFFFFFF
        w1 = (
            (self.engine & 0xF)
            | ((self.opcode & 0xF) << 4)
            | ((self.flags & 0xFF) << 8)
            | ((self.tag & 0xFFFF) << 16)
        )
        w2 = (self.read_banks & 0xFFFF) | ((self.write_banks & 0xFFFF) << 16)
        w3 = (self.wait_mask & 0xFFFF) | ((self.sig_mask & 0xFFFF) << 16)
        words = [
            w0,
            w1,
            w2,
            w3,
            self.src_addr & 0xFFFFFFFF,
            (self.src_addr >> 32) & 0xFFFFFFFF,
            self.dst_addr & 0xFFFFFFFF,
            (self.dst_addr >> 32) & 0xFFFFFFFF,
            self.dims & 0xFFFFFFFF,
            (self.dims >> 32) & 0xFFFFFFFF,
            self.halo_loop & 0xFFFFFFFF,
            (self.halo_loop >> 32) & 0xFFFFFFFF,
            self.quant_vpu & 0xFFFFFFFF,
            (self.quant_vpu >> 32) & 0xFFFFFFFF,
            self.ext & 0xFFFFFFFF,
            (self.ext >> 32) & 0xFFFFFFFF,
        ]
        return CMD_STRUCT.pack(*words)

    @classmethod
    def unpack(cls, raw: bytes) -> CmdPacket:
        if len(raw) != 64:
            raise ValueError(f"CmdPacket requires exactly 64 bytes, got {len(raw)}")
        w = CMD_STRUCT.unpack(raw)
        return cls(
            magic=w[0],
            engine=w[1] & 0xF,
            opcode=(w[1] >> 4) & 0xF,
            flags=(w[1] >> 8) & 0xFF,
            tag=(w[1] >> 16) & 0xFFFF,
            read_banks=w[2] & 0xFFFF,
            write_banks=(w[2] >> 16) & 0xFFFF,
            wait_mask=w[3] & 0xFFFF,
            sig_mask=(w[3] >> 16) & 0xFFFF,
            src_addr=w[4] | (w[5] << 32),
            dst_addr=w[6] | (w[7] << 32),
            dims=w[8] | (w[9] << 32),
            halo_loop=w[10] | (w[11] << 32),
            quant_vpu=w[12] | (w[13] << 32),
            ext=w[14] | (w[15] << 32),
        )


@dataclasses.dataclass(frozen=True)
class VpuInst:
    """Exact 64-bit SIMD VPU micro-instruction matching Chisel VpuInst."""

    op: int
    dst: int = 0
    src0: int = 0
    src1: int = 0
    src2: int = 0
    chain: bool = False
    pred: int = 0
    imm16: int = 0
    ext24: int = 0

    def pack(self) -> int:
        return (
            (self.op & 0x1F)
            | ((self.dst & 0xF) << 5)
            | ((self.src0 & 0xF) << 9)
            | ((self.src1 & 0xF) << 13)
            | ((self.src2 & 0xF) << 17)
            | ((1 if self.chain else 0) << 21)
            | ((self.pred & 0x3) << 22)
            | ((self.imm16 & 0xFFFF) << 24)
            | ((self.ext24 & 0xFFFFFF) << 40)
        )

    @classmethod
    def unpack(cls, raw: int) -> VpuInst:
        imm = (raw >> 24) & 0xFFFF
        if imm >= 0x8000:
            imm -= 0x10000
        return cls(
            op=raw & 0x1F,
            dst=(raw >> 5) & 0xF,
            src0=(raw >> 9) & 0xF,
            src1=(raw >> 13) & 0xF,
            src2=(raw >> 17) & 0xF,
            chain=bool((raw >> 21) & 1),
            pred=(raw >> 22) & 0x3,
            imm16=imm,
            ext24=(raw >> 40) & 0xFFFFFF,
        )


@dataclasses.dataclass(frozen=True)
class TensorDef:
    name: str
    shape: tuple[int, ...]
    dtype: str = "int8"
    is_weight: bool = False

    @property
    def numel(self) -> int:
        n = 1
        for d in self.shape:
            n *= max(1, int(d))
        return n

    @property
    def words(self) -> int:
        return max(1, self.numel)


@dataclasses.dataclass(frozen=True)
class OpNode:
    name: str
    op_type: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    attrs: dict[str, Any] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True)
class GraphIr:
    name: str
    tensors: dict[str, TensorDef]
    nodes: tuple[OpNode, ...]
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]


# Open Custom NPU operator lowering hook registry
NpuOpLowering = Callable[[OpNode, NpuPresetSpec, dict[str, Any]], tuple[list[CmdPacket], list[int]]]
_CUSTOM_NPU_OPS: dict[str, NpuOpLowering] = {}


def register_npu_op(name: str) -> Callable[[NpuOpLowering], NpuOpLowering]:
    """Register an open Custom NPU operator lowering function."""
    def _wrap(fn: NpuOpLowering) -> NpuOpLowering:
        _CUSTOM_NPU_OPS[name] = fn
        return fn
    return _wrap


def get_npu_op(name: str) -> NpuOpLowering | None:
    return _CUSTOM_NPU_OPS.get(name)


def list_npu_ops() -> list[str]:
    return sorted(_CUSTOM_NPU_OPS)
