"""OS BSP and interchange backends: svd, dts, zephyr-dts, u-boot, json-ir."""
from __future__ import annotations

import re
from xml.sax.saxutils import escape

from ..ir import SocModel
from ..registry import backend

_SVD_ACC = {"rw": "read-write", "r": "read-only", "w": "write-only"}


def _ident(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_]", "_", name)
    return f"r_{s}" if (not s or s[0].isdigit()) else s


@backend(
    name="svd",
    language="xml",
    ext=".svd",
    desc="CMSIS-SVD 1.3 XML (lossless round-trip with from_cmsis_svd)",
)
def render_svd(soc: SocModel) -> str:
    L = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<device schemaVersion="1.3" xmlns:xs="http://www.w3.org/2001/XMLSchema-instance"'
        ' xs:noNamespaceSchemaLocation="CMSIS-SVD.xsd">',
        "  <vendor>OpenXiRang</vendor>",
        f"  <name>{escape(soc.name.upper().replace('-', '_'))}</name>",
        f"  <version>{escape(soc.version)}</version>",
        f"  <description>{escape(soc.desc or soc.name)}</description>",
        "  <addressUnitBits>8</addressUnitBits>",
        "  <width>32</width>",
        "  <size>32</size>",
        "  <peripherals>",
    ]
    for d in soc.devices:
        if not d.regs:
            continue
        L += [
            "    <peripheral>",
            f"      <name>{escape(d.name.upper().replace('-', '_'))}</name>",
            f"      <description>{escape(d.desc or d.kind)}</description>",
            f"      <groupName>{escape(d.kind.upper().replace('-', '_'))}</groupName>",
            f"      <baseAddress>{d.base_addr:#x}</baseAddress>",
            "      <addressBlock>",
            "        <offset>0x0</offset>",
            f"        <size>{d.size:#x}</size>",
            "        <usage>registers</usage>",
            "      </addressBlock>",
        ]
        for irq in d.irqs:
            L += [
                "      <interrupt>",
                f"        <name>{escape(irq.name)}</name>",
                f"        <value>{irq.irq_id}</value>",
                "      </interrupt>",
            ]
        L.append("      <registers>")
        for r in sorted(d.regs, key=lambda x: x.offset):
            acc = _SVD_ACC.get(r.access, "read-write")
            L += [
                "        <register>",
                f"          <name>{escape(r.name.upper())}</name>",
                f"          <description>{escape(r.desc or r.name)}</description>",
                f"          <addressOffset>{r.offset:#x}</addressOffset>",
                f"          <size>{r.width}</size>",
                f"          <access>{acc}</access>",
                f"          <resetValue>{r.reset:#x}</resetValue>",
                "          <fields>",
            ]
            for f in r.fields:
                facc = _SVD_ACC.get(f.access, "read-write")
                L += [
                    "            <field>",
                    f"              <name>{escape(f.name.upper())}</name>",
                    f"              <description>{escape(f.desc or f.name)}</description>",
                    f"              <bitOffset>{f.lo}</bitOffset>",
                    f"              <bitWidth>{f.width}</bitWidth>",
                    f"              <access>{facc}</access>",
                ]
                if f.woclr:
                    L.append("              <modifiedWriteValues>oneToClear</modifiedWriteValues>")
                if f.onread == "rclr":
                    L.append("              <readAction>clear</readAction>")
                elif f.onread == "rset":
                    L.append("              <readAction>set</readAction>")
                L.append("            </field>")
            L += ["          </fields>", "        </register>"]
        L += ["      </registers>", "    </peripheral>"]
    L += ["  </peripherals>", "</device>"]
    return "\n".join(L) + "\n"


@backend(
    name="dts",
    language="dts",
    ext=".dts",
    desc="Linux/OpenSBI Devicetree Source (.dts) compilable by dtc",
)
def render_dts(soc: SocModel) -> str:
    L = [
        "/dts-v1/;",
        "",
        "/ {",
        "    #address-cells = <1>;",
        "    #size-cells = <1>;",
        f'    compatible = "openxirang,{soc.name}";',
        f'    model = "OpenXiRang {soc.name}";',
        "",
    ]
    for m in soc.memories:
        if m.kind in ("ram", "sram"):
            L += [
                f"    memory@{m.base:x} {{",
                '        device_type = "memory";',
                f"        reg = <{m.base:#x} {m.size:#x}>;",
                "    };",
                "",
            ]
    L += [
        "    soc {",
        "        #address-cells = <1>;",
        "        #size-cells = <1>;",
        '        compatible = "simple-bus";',
        "        ranges;",
        "",
    ]
    for d in soc.devices:
        node = _ident(d.name).lower()
        L += [
            f"        {node}@{d.base_addr:x} {{",
            f'            compatible = "openxirang,{d.kind}";',
            f"            reg = <{d.base_addr:#x} {d.size:#x}>;",
            '            status = "okay";',
            "        };",
        ]
    L += ["    };", "};"]
    return "\n".join(L) + "\n"


@backend(
    name="zephyr-dts",
    language="dts",
    ext=".overlay",
    desc="Zephyr RTOS Devicetree node definitions",
)
def render_zephyr_dts(soc: SocModel) -> str:
    L = [
        f"/* Zephyr DTS overlay generated by ShouMu for {soc.name} */",
        "/ {",
        "    soc {",
    ]
    for d in soc.devices:
        lbl = _ident(d.name).lower()
        L += [
            f"        {lbl}: {lbl}@{d.base_addr:x} {{",
            f'            compatible = "openxirang,{d.kind}";',
            f"            reg = <{d.base_addr:#x} {d.size:#x}>;",
            f'            label = "{d.name.upper()}";',
            '            status = "okay";',
            "        };",
        ]
    L += ["    };", "};"]
    return "\n".join(L) + "\n"


@backend(
    name="u-boot",
    language="c",
    ext=".h",
    desc="U-Boot SoC board peripheral base header",
)
def render_uboot(soc: SocModel) -> str:
    guard = f"__CONFIG_SHOUMU_{_ident(soc.name).upper()}_H"
    L = [
        f"/* U-Boot board config header generated by ShouMu for {soc.name} */",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
    ]
    for m in soc.memories:
        if m.kind in ("ram", "sram"):
            L.append(f"#define CFG_SYS_SDRAM_BASE {m.base:#010x}UL")
            L.append(f"#define CFG_SYS_SDRAM_SIZE {m.size:#x}UL")
            break
    for d in soc.devices:
        du = _ident(d.name).upper()
        L.append(f"#define CFG_SYS_{du}_BASE {d.base_addr:#010x}UL")
        L.append(f"#define CFG_SYS_{du}_SIZE {d.size:#x}UL")
    L += ["", f"#endif /* {guard} */"]
    return "\n".join(L) + "\n"


@backend(
    name="json-ir",
    language="json",
    ext=".json",
    desc="Canonical ShouMu JSON intermediate representation",
)
def render_json_ir(soc: SocModel) -> str:
    return soc.to_json()
