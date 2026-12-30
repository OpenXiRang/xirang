"""Frozen AMS, RF, clock/power domain, padring, and solved snapshot value objects."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class MacroViews:
    name: str
    rtl: str
    behav_rnm: str
    liberty: str
    lef: str
    gds: str
    spice: str
    sparams: str | None = None

    def required_paths(self) -> tuple[str, ...]:
        base = (self.rtl, self.behav_rnm, self.liberty, self.lef, self.gds, self.spice)
        if self.sparams is not None:
            return base + (self.sparams,)
        return base


@dataclass(frozen=True, slots=True)
class AmsMetricsReceipt:
    macro: str
    vref_v: float | None = None
    tempco_ppm_c: float | None = None
    dnl_lsb: float | None = None
    inl_lsb: float | None = None
    sndr_db: float | None = None
    enob_bits: float | None = None


@dataclass(frozen=True, slots=True)
class RfMetricsReceipt:
    macro: str
    freq_ghz: float
    s11_db: float
    s21_db: float
    s12_db: float
    s22_db: float
    nf_db: float
    iip3_dbm: float
    vco_min_ghz: float | None = None
    vco_max_ghz: float | None = None


@dataclass(frozen=True, slots=True)
class ClockDomainIR:
    name: str
    freq_mhz: float
    parent: str | None = None
    divide_by: int = 1
    multiply_by: int = 1
    async_group: str = ""


@dataclass(frozen=True, slots=True)
class PowerDomainIR:
    name: str
    vdd_mv: int
    switchable: bool = False
    isolation_clamp: str = "0"
    retention: bool = False


@dataclass(frozen=True, slots=True)
class PadSlotIR:
    name: str
    side: str  # north | south | east | west
    direction: str  # input | output | bidir | power | ground | analog
    domain: str = "IO_VDD_3V3"
    drive_ma: int = 8
    diff_pair: str | None = None


@dataclass(frozen=True, slots=True)
class SolvedSnapshot:
    chip: str
    clocks: tuple[ClockDomainIR, ...] = ()
    powers: tuple[PowerDomainIR, ...] = ()
    pads: tuple[PadSlotIR, ...] = ()
    adapters: tuple[dict[str, object], ...] = ()
    reg_base_map: dict[str, int] = field(default_factory=dict)
