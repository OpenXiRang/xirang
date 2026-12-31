"""Bidirectional intermediate representation for ShouMu (寿木) multi-backend SoC SDK."""
from __future__ import annotations

import dataclasses
import json
from typing import Any


@dataclasses.dataclass(frozen=True)
class FieldModel:
    """Bitfield inside a 32-bit hardware register."""

    name: str
    lo: int
    width: int
    access: str = "rw"
    reset: int = 0
    desc: str = ""
    woclr: bool = False
    onread: str = ""

    @property
    def mask(self) -> int:
        return ((1 << self.width) - 1) << self.lo

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> FieldModel:
        return cls(
            name=str(d["name"]),
            lo=int(d.get("lo", 0)),
            width=int(d.get("width", 1)),
            access=str(d.get("access", "rw")),
            reset=int(d.get("reset", 0)),
            desc=str(d.get("desc", "")),
            woclr=bool(d.get("woclr", False)),
            onread=str(d.get("onread", "")),
        )


@dataclasses.dataclass(frozen=True)
class RegModel:
    """Memory-mapped register inside a peripheral device."""

    name: str
    offset: int
    width: int = 32
    access: str = "rw"
    reset: int = 0
    desc: str = ""
    fields: tuple[FieldModel, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        d = dataclasses.asdict(self)
        d["fields"] = [f.to_dict() for f in self.fields]
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> RegModel:
        return cls(
            name=str(d["name"]),
            offset=int(d["offset"]),
            width=int(d.get("width", 32)),
            access=str(d.get("access", "rw")),
            reset=int(d.get("reset", 0)),
            desc=str(d.get("desc", "")),
            fields=tuple(FieldModel.from_dict(f) for f in (d.get("fields") or ())),
        )


@dataclasses.dataclass(frozen=True)
class IrqModel:
    """Interrupt line attached to a peripheral device."""

    name: str
    irq_id: int
    desc: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> IrqModel:
        return cls(
            name=str(d["name"]),
            irq_id=int(d["irq_id"]),
            desc=str(d.get("desc", "")),
        )


@dataclasses.dataclass(frozen=True)
class MemRegionModel:
    """Named memory region (ROM/RAM/MMIO)."""

    name: str
    base: int
    size: int
    kind: str = "ram"

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> MemRegionModel:
        return cls(
            name=str(d["name"]),
            base=int(d["base"]),
            size=int(d["size"]),
            kind=str(d.get("kind", "ram")),
        )


@dataclasses.dataclass(frozen=True)
class DeviceModel:
    """Flattened peripheral or memory-mapped IP block."""

    name: str
    kind: str
    base_addr: int
    size: int
    desc: str = ""
    regs: tuple[RegModel, ...] = ()
    irqs: tuple[IrqModel, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "base_addr": self.base_addr,
            "size": self.size,
            "desc": self.desc,
            "regs": [r.to_dict() for r in self.regs],
            "irqs": [i.to_dict() for i in self.irqs],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> DeviceModel:
        return cls(
            name=str(d["name"]),
            kind=str(d.get("kind", d["name"])),
            base_addr=int(d["base_addr"]),
            size=int(d.get("size", 0x1000)),
            desc=str(d.get("desc", "")),
            regs=tuple(RegModel.from_dict(r) for r in (d.get("regs") or ())),
            irqs=tuple(IrqModel.from_dict(i) for i in (d.get("irqs") or ())),
        )


@dataclasses.dataclass(frozen=True)
class SocModel:
    """Top-level SoC hardware description for ShouMu SDK code generation."""

    name: str
    version: str = "0.1.0"
    arch: str = "riscv"
    bus: str = "axi4lite"
    irq_controller: str = "plic"
    desc: str = ""
    devices: tuple[DeviceModel, ...] = ()
    memories: tuple[MemRegionModel, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "arch": self.arch,
            "bus": self.bus,
            "irq_controller": self.irq_controller,
            "desc": self.desc,
            "devices": [d.to_dict() for d in self.devices],
            "memories": [m.to_dict() for m in self.memories],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> SocModel:
        return cls(
            name=str(d["name"]),
            version=str(d.get("version", "0.1.0")),
            arch=str(d.get("arch", "riscv")),
            bus=str(d.get("bus", "axi4lite")),
            irq_controller=str(d.get("irq_controller", "plic")),
            desc=str(d.get("desc", "")),
            devices=tuple(DeviceModel.from_dict(x) for x in (d.get("devices") or ())),
            memories=tuple(MemRegionModel.from_dict(m) for m in (d.get("memories") or ())),
        )

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False) + "\n"

    @classmethod
    def from_json(cls, text: str) -> SocModel:
        return cls.from_dict(json.loads(text))
