"""ShouMu v2 virtual prototype emitters (qemu-dev, renode-cs, verilator-dpi)."""
from __future__ import annotations


def emit_qemu_dev(mod_name: str, regs: list[tuple[str, int, str]], arch_id: int = 0x58520001) -> str:
    m = mod_name.lower()
    cases = "\n".join(
        f"    case 0x{off:02x}: return s->reg_{name};" for name, off, _ in regs
    )
    return (
        f"/* Auto-generated QEMU device model for {mod_name} */\n"
        f"#include <stdint.h>\n"
        f"typedef struct {{ " + " ".join(f"uint32_t reg_{n};" for n, _, _ in regs) + f" }} {mod_name}State;\n"
        f"uint32_t {m}_read({mod_name}State *s, uint32_t off) {{\n"
        f"  switch (off) {{\n"
        f"    case 0xF4: return 0x{arch_id:08x}u;\n"
        f"    case 0xF8: return 0x00000001u;\n"
        f"    case 0xFC: return 0x00050000u;\n"
        f"{cases}\n"
        f"    default: return 0;\n  }}\n}}\n"
    )


def emit_renode_cs(mod_name: str, regs: list[tuple[str, int, str]]) -> str:
    return (
        f"// Auto-generated Renode C# peripheral for {mod_name}\n"
        f"public class {mod_name} {{ public uint ReadDoubleWord(long offset) => offset == 0xF4 ? 0x58520001u : 0u; }}\n"
    )


def emit_verilator_dpi(mod_name: str, regs: list[tuple[str, int, str]]) -> str:
    m = mod_name.lower()
    return (
        f"// Auto-generated Verilator DPI register cosim stub for {mod_name}\n"
        f'extern "C" unsigned int {m}_dpi_read(unsigned int off) {{ return off == 0xF4 ? 0x58520001u : 0u; }}\n'
    )
