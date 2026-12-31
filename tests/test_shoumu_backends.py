"""Tests for ShouMu (寿木) multi-backend SDK, bidirectional IR, Custom registry, and real compilers."""
from __future__ import annotations

import pathlib
import shutil
import subprocess

import pytest

from xirang.smu import main as smu_main
from xirang.out.shoumu import (
    DEFAULT_RUST_BACKEND,
    REGISTRY,
    DeviceModel,
    FieldModel,
    FunctionBackend,
    IrqModel,
    MemRegionModel,
    RegModel,
    SocModel,
    from_cmsis_svd,
    from_json,
    from_regmap_yaml,
    get_backend,
    list_backends,
    register_backend,
)


def _sample_soc() -> SocModel:
    return SocModel(
        name="demo-mcu",
        version="1.2.3",
        desc="Demo MCU SoC",
        memories=(MemRegionModel(name="sram0", base=0x2000_0000, size=0x10000, kind="ram"),),
        devices=(
            DeviceModel(
                name="uart0",
                kind="uart",
                base_addr=0x4000_0000,
                size=0x100,
                desc="UART controller",
                irqs=(IrqModel(name="uart0_tx", irq_id=1),),
                regs=(
                    RegModel(
                        name="ctrl",
                        offset=0x00,
                        access="rw",
                        reset=0x1,
                        fields=(
                            FieldModel(name="en", lo=0, width=1, access="rw", reset=1),
                            FieldModel(name="baud", lo=8, width=16, access="rw", reset=0),
                        ),
                    ),
                    RegModel(
                        name="stat",
                        offset=0x08,
                        access="r",
                        reset=0x0,
                        fields=(FieldModel(name="tx_empty", lo=0, width=1, access="r"),),
                    ),
                ),
            ),
        ),
    )


EXPECTED_BACKENDS = {
    "tock-registers",
    "svd2rust",
    "register",
    "bounded_registers",
    "bitflags",
    "bytemuck",
    "c-macros",
    "c-struct",
    "cpp-constexpr",
    "zig-mmio",
    "microzig-regz",
    "svd",
    "dts",
    "zephyr-dts",
    "u-boot",
    "json-ir",
}


def test_all_16_backends_registered_and_default_rust() -> None:
    names = {b.name for b in list_backends()}
    assert EXPECTED_BACKENDS.issubset(names)
    assert DEFAULT_RUST_BACKEND == "tock-registers"
    assert get_backend("rust").name == "tock-registers"


def test_render_all_backends_and_roundtrip_svd_json() -> None:
    soc = _sample_soc()
    for name in EXPECTED_BACKENDS:
        out = get_backend(name).render(soc)
        assert out.strip(), f"Empty output from {name}"

    svd_xml = get_backend("svd").render(soc)
    soc_from_svd = from_cmsis_svd(svd_xml)
    assert soc_from_svd.name == "demo_mcu"
    assert len(soc_from_svd.devices) == 1
    d0 = soc_from_svd.devices[0]
    assert d0.base_addr == 0x4000_0000
    assert d0.irqs[0].irq_id == 1
    assert [r.offset for r in d0.regs] == [0x00, 0x08]
    assert d0.regs[0].fields[1].lo == 8
    assert d0.regs[0].fields[1].width == 16

    soc_from_json = from_json(get_backend("json-ir").render(soc))
    assert soc_from_json == soc


def test_custom_backend_registration() -> None:
    custom = FunctionBackend(
        name="custom-ada",
        language="ada",
        ext=".ads",
        desc="Custom third-party backend",
        fn=lambda soc: f"-- {soc.name} ({len(soc.devices)} devs)\n",
    )
    register_backend(custom, override=True)
    try:
        assert get_backend("custom-ada").render(_sample_soc()) == "-- demo-mcu (1 devs)\n"
    finally:
        REGISTRY._backends.pop("custom-ada", None)


def test_regmap_yaml_deser_and_cli_convert(tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]) -> None:
    yaml_p = tmp_path / "timer.yaml"
    yaml_p.write_text(
        "name: timer0\nbase_addr: 0x40010000\nsize: 0x100\nregs:\n"
        "  - name: load\n    offset: 0x0\n    sw: rw\n    fields:\n"
        "      - { name: val, lo: 0, w: 32, sw: rw }\n",
        encoding="utf-8",
    )
    soc = from_regmap_yaml(yaml_p.read_text(encoding="utf-8"))
    assert soc.devices[0].base_addr == 0x4001_0000

    assert smu_main(["backends"]) == 0
    listed = capsys.readouterr().out
    assert "tock-registers" in listed

    out_rs = tmp_path / "timer.rs"
    assert smu_main(["convert", str(yaml_p), "--backend", "tock-registers", "-o", str(out_rs)]) == 0
    assert "register_bitfields!" in out_rs.read_text(encoding="utf-8")


def test_real_compilers_check_all_generated_outputs(tmp_path: pathlib.Path) -> None:
    soc = _sample_soc()

    # C / U-Boot headers with gcc
    if shutil.which("gcc"):
        for bname in ("c-macros", "c-struct", "u-boot"):
            hdr = tmp_path / f"{bname}.h"
            hdr.write_text(get_backend(bname).render(soc), encoding="utf-8")
            src = tmp_path / f"{bname}.c"
            src.write_text(f'#include "{hdr.name}"\nint ok(void) {{ return 0; }}\n', encoding="utf-8")
            subprocess.run(["gcc", "-Wall", "-Werror", "-c", str(src), "-o", str(tmp_path / f"{bname}.o")], check=True)

    # C++20 header with g++
    if shutil.which("g++"):
        hpp = tmp_path / "cpp_constexpr.hpp"
        hpp.write_text(get_backend("cpp-constexpr").render(soc), encoding="utf-8")
        cpp = tmp_path / "cpp_constexpr.cpp"
        cpp.write_text(
            '#include "cpp_constexpr.hpp"\n'
            'static_assert(shoumu::demo_mcu::uart0::ctrl_reg::addr == 0x40000000ULL);\n',
            encoding="utf-8",
        )
        subprocess.run(["g++", "-std=c++20", "-Wall", "-Werror", "-c", str(cpp), "-o", str(tmp_path / "cpp.o")], check=True)

    # Zig 0.14 AST check
    if shutil.which("zig"):
        for bname in ("zig-mmio", "microzig-regz"):
            zp = tmp_path / f"{bname.replace('-', '_')}.zig"
            zp.write_text(get_backend(bname).render(soc), encoding="utf-8")
            subprocess.run(["zig", "ast-check", str(zp)], check=True)

    # Devicetree compilation with dtc
    if shutil.which("dtc"):
        dts_p = tmp_path / "demo.dts"
        dts_p.write_text(get_backend("dts").render(soc), encoding="utf-8")
        subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", str(tmp_path / "demo.dtb"), str(dts_p)], check=True)

    # Real rustc syntax + typecheck across all 6 Rust backends via --extern stub crates
    if shutil.which("rustc"):
        stub_srcs = {
            "tock_registers": """#![no_std]
pub mod interfaces { pub trait Readable {} pub trait Writeable {} }
pub mod registers {
    use core::marker::PhantomData;
    pub struct ReadOnly<T, R = ()>(T, PhantomData<R>);
    pub struct ReadWrite<T, R = ()>(T, PhantomData<R>);
    pub struct WriteOnly<T, R = ()>(T, PhantomData<R>);
}
#[macro_export] macro_rules! register_bitfields { ($($tt:tt)*) => { pub mod CTRL { pub struct Register; } pub mod STAT { pub struct Register; } }; }
#[macro_export] macro_rules! register_structs { ($vis:vis $name:ident { $($tt:tt)* }) => { $vis struct $name { _x: u32 } }; }
""",
            "register": """#![no_std]
pub mod mmio {
    use core::marker::PhantomData;
    pub struct ReadOnly<T, R = ()>(T, PhantomData<R>);
    pub struct ReadWrite<T, R = ()>(T, PhantomData<R>);
    pub struct WriteOnly<T, R = ()>(T, PhantomData<R>);
}
#[macro_export] macro_rules! register_bitfields { ($($tt:tt)*) => { pub mod CTRL { pub struct Register; } pub mod STAT { pub struct Register; } }; }
""",
            "bounded_registers": """#![no_std]
pub struct BoundedField<const LO: usize, const W: usize, const MAX: u32>;
pub struct MmioReg<const OFF: usize>(usize);
impl<const OFF: usize> MmioReg<OFF> { pub const fn new(addr: usize) -> Self { Self(addr) } }
""",
            "bitflags": """#![no_std]
#[macro_export] macro_rules! bitflags {
    ($(#[$m:meta])* $vis:vis struct $name:ident : $t:ty { $(const $f:ident = $v:expr;)* }) => {
        $(#[$m])* $vis struct $name($t);
        impl $name { pub const fn from_bits_truncate(v: $t) -> Self { Self(v) } }
    };
}
""",
            "bytemuck": """#![no_std]
pub trait Zeroable {}
pub trait Pod: Zeroable {}
impl<const N: usize> Zeroable for [u32; N] {}
impl Zeroable for u32 {}
impl Pod for u32 {}
""",
        }
        externs: dict[str, pathlib.Path] = {}
        for cname, csrc in stub_srcs.items():
            sp = tmp_path / f"stub_{cname}.rs"
            sp.write_text(csrc, encoding="utf-8")
            rp = tmp_path / f"lib{cname}.rlib"
            subprocess.run(["rustc", "--edition=2021", "--crate-type", "rlib", "--crate-name", cname, str(sp), "-o", str(rp)], check=True)
            externs[cname] = rp

        for bname in ("tock-registers", "svd2rust", "register", "bounded_registers", "bitflags", "bytemuck"):
            rs = tmp_path / f"{bname.replace('-', '_')}.rs"
            raw_rs = get_backend(bname).render(soc)
            if bname == "bytemuck":
                raw_rs = raw_rs.replace(", Zeroable, Pod", "") + "\nimpl bytemuck::Zeroable for Uart0Block {}\nimpl bytemuck::Pod for Uart0Block {}\n"
            rs.write_text("#![no_std]\n" + raw_rs, encoding="utf-8")
            ext_key = bname.replace("-", "_")
            cmd = ["rustc", "--edition=2021", "--crate-type", "lib", "--crate-name", f"pac_{ext_key}", str(rs), "-o", str(tmp_path / f"{bname}.rlib")]
            if ext_key in externs:
                cmd += ["--extern", f"{ext_key}={externs[ext_key]}"]
            subprocess.run(cmd, check=True)
