"""导出设备树源（`.dts`）与整颗芯片的 C 头。

寿木 SDK 的 Linux BSP 与 C 那一支从这里来。每个实例的节点名、附加的
`compatible` 与属性写在它自己清单的 `dt:` 里，缺省节点名就是包名，`compatible`
总带一条 `openxirang,<包名>`。**中断本版不导**：今天的中断连线在 `connect:` 里是
BSV 表达式，从那里猜出来的中断号不可信，等连线闭合给出结构化的连接再补。
"""
from .chip import devices, ident, props
from .target import Ctx, target


def _val(v) -> str:
    if v is True:
        return ""
    if isinstance(v, int):
        return f" = <{v:#x}>" if v > 9 else f" = <{v}>"
    if isinstance(v, list):
        return " = " + ", ".join(f'"{x}"' for x in v)
    return f' = "{v}"'


def _irq_map(ctx: Ctx) -> tuple[str | None, dict[str, list[int]]]:
    """从顶层装配的 `connect:` / `links:` 提取结构化中断路由 `(plic_label, dev -> [irq_id])`。"""
    top = ctx.pkgs.get(ctx.res.top)
    if top is None:
        return None, {}
    devs = devices(ctx)
    plic = next((d for d in devs if d.of in ("plic", "aplic") or any(k in (d.dt.get("compatible") or []) for k in ("plic", "aplic"))), None)
    if plic is None:
        return None, {}
    routes: dict[str, list[int]] = {}
    for entry in (top.ip.get("connect") or []) + (top.ip.get("links") or []):
        if not isinstance(entry, dict):
            continue
        frm = str(entry.get("from", ""))
        to = str(entry.get("to", ""))
        if not to.startswith(f"{plic.name}."):
            continue
        src_inst = frm.split(".", 1)[0]
        irq_id = entry.get("irq")
        if irq_id is None and "[" in to and "]" in to:
            try:
                irq_id = int(to.split("[", 1)[1].split("]", 1)[0], 0)
            except ValueError:
                irq_id = None
        if isinstance(irq_id, int):
            routes.setdefault(src_inst, []).append(irq_id)
    return ident(plic.name), routes


def _node(d, lines: list[str], ind: str, cpu_reg: int | None = None,
          plic_label: str | None = None, irqs: list[int] | None = None) -> None:
    name = d.dt.get("node", d.of)
    unit = cpu_reg if cpu_reg is not None else d.addr
    compat = [f"openxirang,{d.of}", *(d.dt.get("compatible") or [])]
    label = ident(d.name)
    head = f"{label}: {name}@{unit:x} {{" if unit is not None else f"{label}: {name} {{"
    lines.append(ind + head)
    lines.append(f"{ind}\tcompatible = " + ", ".join(f'"{c}"' for c in compat) + ";")
    if cpu_reg is not None:
        lines += [f'{ind}\tdevice_type = "cpu";', f"{ind}\treg = <{cpu_reg}>;"]
    elif d.addr is not None:
        lines.append(f"{ind}\treg = <{d.addr:#x} {d.size:#x}>;")
    if plic_label and label == plic_label:
        lines += [f"{ind}\tinterrupt-controller;", f"{ind}\t#interrupt-cells = <1>;"]
    if plic_label and irqs:
        lines.append(f"{ind}\tinterrupt-parent = <&{plic_label}>;")
        lines.append(f"{ind}\tinterrupts = <{' '.join(str(x) for x in irqs)}>;")
    prop_list = props(d.dt, d.knobs)
    prop_names = {k for k, _ in prop_list}
    if name == "gpio" or d.of == "gpio":
        if "gpio-controller" not in prop_names:
            lines.append(f"{ind}\tgpio-controller;")
        if "#gpio-cells" not in prop_names:
            lines.append(f"{ind}\t#gpio-cells = <2>;")
    if (name == "pwm" or d.of == "pwm") and "#pwm-cells" not in prop_names:
        lines.append(f"{ind}\t#pwm-cells = <3>;")
    if d.pin_modes:
        lines.append(f"{ind}\txirang,pin-modes = " + ", ".join(f'"{m}"' for m in d.pin_modes) + ";")
    for k, v in prop_list:
        lines.append(f"{ind}\t{k}{_val(v)};")
    # 属性必须写在子节点前面，dtc 否则拒收
    lines.append(f'{ind}\tstatus = "okay";')
    if cpu_reg is not None and "riscv" in (d.dt.get("compatible") or []):
        lines += [f"{ind}\t{label}_intc: interrupt-controller {{",
                  f"{ind}\t\t#interrupt-cells = <1>;",
                  f"{ind}\t\tinterrupt-controller;",
                  f'{ind}\t\tcompatible = "riscv,cpu-intc";',
                  f"{ind}\t}};"]
    lines.append(ind + "};")


@target(name="dts", ext=".dts", desc="设备树源，dtc 编成 .dtb 给 Linux")
def to_dts(ctx: Ctx) -> str:
    devs = devices(ctx)
    plic_label, irq_routes = _irq_map(ctx)
    cpus = [d for d in devs if d.dt.get("node") == "cpu"]
    mems = [d for d in devs if d.dt.get("node") == "memory" and d.addr is not None]
    mmio = [d for d in devs if d not in cpus and d not in mems and d.addr is not None and d.space == "mmio"]
    pcie = [d for d in devs if d not in cpus and d not in mems and d.addr is not None and d.space == "pcie"]
    serial_dev = next((d for d in mmio if d.dt.get("node") == "serial" or d.of == "uart"), None)
    L = ["// 由 xirang 生成，勿手改。导的是已解出的那一份配置", "/dts-v1/;", "",
         "/ {", "\t#address-cells = <1>;", "\t#size-cells = <1>;",
         f'\tcompatible = "openxirang,{ctx.res.top}";', f'\tmodel = "OpenXiRang {ctx.res.top}";', ""]
    if serial_dev is not None:
        sname = serial_dev.dt.get("node", serial_dev.of)
        L += ["\tchosen {", f'\t\tstdout-path = "/soc/{sname}@{serial_dev.addr:x}";', "\t};", ""]
    if cpus:
        L += ["\tcpus {", "\t\t#address-cells = <1>;", "\t\t#size-cells = <0>;",
              "\t\ttimebase-frequency = <10000000>;"]
        for n, d in enumerate(cpus):
            _node(d, L, "\t\t", cpu_reg=n)
        L += ["\t};", ""]
    for d in mems:
        L += [f"\tmemory@{d.addr:x} {{", '\t\tdevice_type = "memory";',
              f"\t\treg = <{d.addr:#x} {d.size:#x}>;", "\t};", ""]
    if mmio:
        L += ["\tsoc {", "\t\t#address-cells = <1>;", "\t\t#size-cells = <1>;",
              '\t\tcompatible = "simple-bus";', "\t\tranges;"]
        for d in sorted(mmio, key=lambda x: x.addr or 0):
            _node(d, L, "\t\t", plic_label=plic_label, irqs=irq_routes.get(d.name))
        L += ["\t};"]
    if pcie:
        p_min = min(d.addr for d in pcie if d.addr is not None)
        p_max = max((d.addr or 0) + (d.size or 0x1000) for d in pcie)
        p_span = max(0x1000, p_max - p_min)
        L += ["", f"\tpcie@{p_min:x} {{",
              '\t\tcompatible = "pci-host-ecam-generic";',
              '\t\tdevice_type = "pci";',
              "\t\t#address-cells = <3>;",
              "\t\t#size-cells = <2>;",
              "\t\tbus-range = <0x00 0xff>;",
              f"\t\tranges = <0x02000000 0x0 {p_min:#x} {p_min:#x} 0x0 {p_span:#x}>;"]
        for d in sorted(pcie, key=lambda x: x.addr or 0):
            lbl = ident(d.name)
            nname = d.dt.get("node", d.of)
            compat = [f"openxirang,{d.of}", *(d.dt.get("compatible") or [])]
            L += [f"\t\t{lbl}: {nname}@{d.addr:x} {{",
                  "\t\t\tcompatible = " + ", ".join(f'"{c}"' for c in compat) + ";",
                  f"\t\t\treg = <0x02000000 0x0 {d.addr:#x} 0x0 {d.size:#x}>;"]
            if d.bar is not None:
                L.append(f"\t\t\txirang,bar = <{d.bar}>;")
            if d.bdf:
                L.append(f'\t\t\txirang,bdf = "{d.bdf}";')
            L.append("\t\t};")
        L += ["\t};"]
    L += ["};", ""]
    return "\n".join(L)


@target(name="h", ext=".h", desc="整颗芯片的 C 头：各实例的基址，并引入各 IP 的寄存器头")
def to_header(ctx: Ctx) -> str:
    guard = ident(ctx.res.top).upper() + "_H"
    L = ["/* 由 xirang 生成，勿手改。各 IP 的寄存器偏移在它自己的头里 */",
         f"#ifndef {guard}", f"#define {guard}", "", "#include <stdint.h>"]
    devs = [d for d in devices(ctx) if d.addr is not None]
    seen = []
    for d in devs:
        rm = getattr(d.pkg, "regmap", None)
        ip = rm.get("ip", d.of) if rm else None
        if ip and ip not in seen:
            seen.append(ip)
            L.append(f'#include "{ip}.h"')
    L += ["", "#define REG32(base, off) (*(volatile uint32_t *)((uintptr_t)(base) + (off)))", ""]
    for d in sorted(devs, key=lambda x: x.addr or 0):
        if ident(d.name) in seen:        # 实例与 IP 同名：IP 头里那个 _BASE 是寄存器图自己的基址
            L.append(f"#undef {ident(d.name).upper()}_BASE")
        L.append(f"#define {ident(d.name).upper()}_BASE {d.addr:#010x}u")
        L.append(f"#define {ident(d.name).upper()}_SIZE {d.size:#x}u")
    L += ["", "#endif", ""]
    return "\n".join(L)
