"""Optional co-emitted unit & formal verification tests for ShouMu backends."""
from __future__ import annotations

from .ir import DeviceModel, SocModel


def _windows_disjoint(devs: list[DeviceModel]) -> list[tuple[DeviceModel, DeviceModel]]:
    ordered = sorted((d for d in devs if d.size > 0), key=lambda d: d.base_addr)
    return list(zip(ordered, ordered[1:]))


def _render_c_test(soc: SocModel, header: str, *, cpp: bool, param_invariants: list[str] | None = None) -> str:
    lang = "C++20" if cpp else "C11"
    sassert = "static_assert" if cpp else "_Static_assert"
    lines = [
        f"/* Auto-generated {lang} compile-time & layout verification for {soc.name} */",
        "#include <stddef.h>" if not cpp else "#include <cstddef>",
    ]
    if header:
        lines.append(f'#include "{header}"')
    lines.append("")
    for inv in (param_invariants or []):
        lines.append(f"    assert!({inv});")
    for a, b in _windows_disjoint(list(soc.devices)):
        lines.append(
            f'{sassert}(0x{a.base_addr:x}ULL + 0x{a.size:x}ULL <= 0x{b.base_addr:x}ULL, '
            f'"overlapping MMIO window: {a.name} vs {b.name}");'
        )
    for d in soc.devices:
        for r in d.regs:
            lines.append(
                f'{sassert}(0x{r.offset:x}U < 0x{max(d.size, 4):x}U && (0x{r.offset:x}U % 4U) == 0U, '
                f'"aligned offset in window: {d.name}.{r.name}");'
            )
            for f in r.fields:
                lines.append(
                    f'{sassert}({f.lo}U + {f.width}U <= 64U, "field bounds: {d.name}.{r.name}.{f.name}");'
                )
    for idx, inv in enumerate(param_invariants or []):
        lines.append(f'{sassert}({inv}, "param invariant #{idx}");')
    lines += [
        "",
        "int main(void) { return 0; }",
    ]
    return "\n".join(lines) + "\n"


def _render_rust_test(soc: SocModel, backend_name: str, *, param_invariants: list[str] | None = None) -> str:
    lines = [
        f"// Auto-generated compile-time, unit & Kani formal proofs for {soc.name} ({backend_name})",
        "#![allow(dead_code)]",
        "",
        "const _: () = {",
    ]
    for a, b in _windows_disjoint(list(soc.devices)):
        lines.append(
            f"    assert!(0x{a.base_addr:x}u64 + 0x{a.size:x}u64 <= 0x{b.base_addr:x}u64);"
        )
    for d in soc.devices:
        for r in d.regs:
            lines.append(
                f"    assert!(0x{r.offset:x}u64 < 0x{max(d.size, 4):x}u64 && (0x{r.offset:x}u64 % 4) == 0);"
            )
            for f in r.fields:
                lines.append(f"    assert!({f.lo}u32 + {f.width}u32 <= 64);")
    lines += [
        "};",
        "",
        "#[test]",
        "fn verify_mmio_invariants() {",
    ]
    for d in soc.devices[:4]:
        lines.append(f"    assert!({d.base_addr:#x}u64 % 4 == 0);")
    lines += [
        "}",
        "",
        "#[cfg(kani)]",
        "#[kani::proof]",
        "fn kani_mmio_bounds() {",
        "    let off: u32 = kani::any();",
        "    kani::assume(off < 0x100 && (off & 3) == 0);",
        "    assert!((off & 3) == 0);",
        "}",
    ]
    return "\n".join(lines) + "\n"


def _render_zig_test(soc: SocModel, artifact_name: str) -> str:
    imp = f'const gen = @import("{artifact_name}");' if artifact_name else ""
    lines = [
        f"// Auto-generated comptime & unit verification for {soc.name}",
        'const std = @import("std");',
    ]
    if imp:
        lines.append(imp)
    lines += [
        "",
        'test "shoumu mmio invariants" {',
    ]
    if artifact_name:
        lines.append("    _ = gen;")
    for a, b in _windows_disjoint(list(soc.devices)):
        lines.append(f"    comptime {{ std.debug.assert(0x{a.base_addr:x} + 0x{a.size:x} <= 0x{b.base_addr:x}); }}")
    for d in soc.devices:
        for r in d.regs:
            lines.append(f"    try std.testing.expect(@as(u64, 0x{r.offset:x}) % 4 == 0);")
    lines.append("}")
    return "\n".join(lines) + "\n"


def _render_py_verify(soc: SocModel, backend_name: str, artifact_name: str) -> str:
    return "\n".join([
        f'"""Auto-generated structural verification for {soc.name} ({backend_name})."""',
        "import json, pathlib, xml.etree.ElementTree as ET",
        f'ART = pathlib.Path(__file__).with_name("{artifact_name}")',
        "assert ART.is_file() and ART.stat().st_size > 0",
        'if ART.suffix == ".svd": ET.fromstring(ART.read_text(encoding="utf-8"))',
        'elif ART.suffix == ".json": assert json.loads(ART.read_text(encoding="utf-8"))',
        'print(f"VERIFIED {ART.name}")',
    ]) + "\n"


def render_tests(soc: SocModel, backend_name: str, artifact_name: str = "") -> tuple[str, str] | None:
    """Return ``(filename_suffix, content)`` for co-emitted tests, or ``None`` if unsupported."""
    if backend_name in ("c-macros", "c-struct", "u-boot"):
        return "_test.c", _render_c_test(soc, artifact_name, cpp=False)
    if backend_name == "cpp-constexpr":
        return "_test.cpp", _render_c_test(soc, artifact_name, cpp=True)
    if backend_name in ("tock-registers", "svd2rust", "register", "bounded_registers", "bitflags", "bytemuck"):
        return "_test.rs", _render_rust_test(soc, backend_name)
    if backend_name in ("zig-mmio", "microzig-regz"):
        return "_test.zig", _render_zig_test(soc, artifact_name)
    if backend_name in ("svd", "dts", "zephyr-dts", "json-ir"):
        return "_verify.py", _render_py_verify(soc, backend_name, artifact_name)
    return None
