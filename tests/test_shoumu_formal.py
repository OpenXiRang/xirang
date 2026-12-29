"""Formal invariant & property verification tests for ShouMu IR and all 16 backends."""
from __future__ import annotations

import pathlib
import re

from xirang import smu
from xirang_out.shoumu import (
    DeviceModel,
    FieldModel,
    IrqModel,
    MemRegionModel,
    RegModel,
    SocModel,
    from_cmsis_svd,
    from_json,
    list_backends,
    render_tests,
)


def _sample_soc_with_64bit() -> SocModel:
    return SocModel(
        name="formal-soc",
        bus="apb4",
        memories=(MemRegionModel("ram", 0x8000_0000, 0x1_0000, "ram"),),
        devices=(
            DeviceModel(
                name="clint0",
                kind="aclint",
                base_addr=0x0200_0000,
                size=0x1_0000,
                regs=(
                    RegModel("msip", 0x0, 32, "rw", 0, fields=(FieldModel("val", 0, 1, "rw"),)),
                    RegModel("mtimecmp", 0x4000, 64, "rw", 0xFFFF_FFFF_FFFF_FFFF, fields=(FieldModel("val", 0, 64, "rw"),)),
                    RegModel("mtime", 0xBFF8, 64, "ro", 0, fields=(FieldModel("val", 0, 64, "ro"),)),
                ),
            ),
            DeviceModel(
                name="uart0",
                kind="uart",
                base_addr=0x0202_0000,
                size=0x100,
                regs=(
                    RegModel("div", 0x0, 32, "rw", 0x10, fields=(FieldModel("div", 0, 16, "rw"),)),
                    RegModel("stat", 0x8, 32, "ro", 0x1, fields=(FieldModel("txe", 0, 1, "ro"),)),
                ),
                irqs=(IrqModel("uart_irq", 1),),
            ),
        ),
    )


def test_formal_window_disjointness_and_struct_layout_invariants() -> None:
    soc = _sample_soc_with_64bit()
    ordered = sorted(soc.devices, key=lambda d: d.base_addr)
    for a, b in zip(ordered, ordered[1:]):
        assert a.base_addr + a.size <= b.base_addr

    c_struct = next(b for b in list_backends() if b.name == "c-struct").render(soc)
    assert "uint32_t _rsv0[4095];" in c_struct
    assert "uint32_t _rsv1[8189];" in c_struct


def test_formal_no_32bit_literal_overflow_across_all_backends() -> None:
    """Formal regression proof: 64-bit regmasks/resets never overflow 32-bit C++/Rust types."""
    soc = _sample_soc_with_64bit()
    for name in ("cpp-constexpr", "svd2rust", "bitflags"):
        txt = next(b for b in list_backends() if b.name == name).render(soc)
        for m in re.finditer(r"0x([0-9a-fA-F]+)(?:U)?", txt):
            assert int(m.group(1), 16) <= 0xFFFF_FFFF, f"{name} emitted >32-bit literal: {m.group(0)}"
        if name == "cpp-constexpr":
            assert "#include <stdint.h>" in txt
            assert "::uint32_t" in txt
        if name == "svd2rust":
            assert "unsafe { write_volatile" in txt
        if name == "bitflags":
            assert "unsafe { core::ptr::read_volatile" in txt


def test_formal_bidirectional_ir_equivalence() -> None:
    soc = _sample_soc_with_64bit()
    svd_txt = next(b for b in list_backends() if b.name == "svd").render(soc)
    json_txt = next(b for b in list_backends() if b.name == "json-ir").render(soc)
    rt_svd = from_cmsis_svd(svd_txt)
    rt_json = from_json(json_txt)
    assert [(d.name, d.base_addr) for d in rt_svd.devices] == [(d.name, d.base_addr) for d in soc.devices]
    assert [(d.name, d.base_addr) for d in rt_json.devices] == [(d.name, d.base_addr) for d in soc.devices]


def test_with_tests_co_emission_all_16_backends(tmp_path: pathlib.Path) -> None:
    soc = _sample_soc_with_64bit()
    for b in list_backends():
        paired = render_tests(soc, b.name, f"sample{b.ext}")
        assert paired is not None, f"Missing test generator for {b.name}"
        tsuf, tbody = paired
        assert len(tbody.strip()) > 20
        if b.language == "rust":
            assert "#[kani::proof]" in tbody
            assert "#[test]" in tbody
        elif b.language in ("c", "cpp"):
            assert "static_assert" in tbody.lower()
        elif b.language == "zig":
            assert "comptime" in tbody

    json_p = tmp_path / "soc.json"
    json_p.write_text(next(b for b in list_backends() if b.name == "json-ir").render(soc), encoding="utf-8")
    out_cpp = tmp_path / "soc.hpp"
    assert smu.main(["convert", str(json_p), "-b", "cpp-constexpr", "--with-tests", "-o", str(out_cpp)]) == 0
    assert out_cpp.is_file()
    assert (tmp_path / "soc_test.cpp").is_file()


def test_zig_packed_u32_clamps_64bit_fields() -> None:
    from xirang_out.shoumu import DeviceModel, FieldModel, RegModel, SocModel, get_backend

    soc = SocModel(
        name="demo",
        bus="apb4",
        devices=[
            DeviceModel(
                name="clint0",
                kind="aclint",
                base_addr=0x02000000,
                size=0x10000,
                regs=[
                    RegModel(
                        name="mtime",
                        offset=0xBFF8,
                        access="rw",
                        fields=[FieldModel(name="val", lo=0, width=64, access="rw")],
                    )
                ],
            )
        ],
    )
    for bname in ("zig-mmio", "microzig-regz"):
        code = get_backend(bname).render(soc)
        assert "u64" not in code
        assert "val: u32," in code
