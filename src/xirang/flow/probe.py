"""Symbolic silicon probe interpreter (smu probe read/write/dump/ber/mbist)."""
from __future__ import annotations

from dataclasses import dataclass

from xirang.back.probe_io import ProbeTransport


@dataclass(frozen=True, slots=True)
class RegField:
    name: str
    lsb: int
    width: int
    sw: str = "rw"  # rw | ro | w1c


class SymbolicProbe:
    """Binds register offset/field dictionaries to a ProbeTransport with safe w1c RMW."""

    def __init__(self, transport: ProbeTransport, reg_map: dict[str, tuple[int, dict[str, RegField]]]) -> None:
        self.t = transport
        self.reg_map = reg_map

    def read_reg(self, path: str) -> int:
        addr, _ = self.reg_map[path]
        return self.t.read32(addr)

    def write_field(self, reg_path: str, field_name: str, value: int) -> int:
        addr, fields = self.reg_map[reg_path]
        cur = self.t.read32(addr)
        # Safe w1c handling: zero all neighboring w1c bits so unrelated IRQs are never cleared!
        safe = cur
        for f in fields.values():
            if f.sw == "w1c":
                safe &= ~(((1 << f.width) - 1) << f.lsb)
        tgt = fields[field_name]
        mask = ((1 << tgt.width) - 1) << tgt.lsb
        nxt = (safe & ~mask) | ((value << tgt.lsb) & mask)
        self.t.write32(addr, nxt)
        return nxt

    def dump_diff_reset(self, resets: dict[str, int]) -> dict[str, tuple[int, int]]:
        diffs: dict[str, tuple[int, int]] = {}
        for path, (addr, _) in self.reg_map.items():
            got = self.t.read32(addr)
            exp = resets.get(path, 0)
            if got != exp:
                diffs[path] = (got, exp)
        return diffs

    def ber_upper_bound(self, errors: int, bits: int) -> float:
        return 1.0 if bits <= 0 else max(errors, 3.0) / float(bits)
