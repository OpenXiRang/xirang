"""Pure projections from SolvedSnapshot to multi-clock SDC/XDC and IEEE 1801 UPF."""
from __future__ import annotations

from xirang.core.ams_model import SolvedSnapshot


def emit_sdc(snap: SolvedSnapshot) -> str:
    lines = [f"# Generated SDC for {snap.chip}"]
    groups: dict[str, list[str]] = {}
    for c in snap.clocks:
        period = 1000.0 / c.freq_mhz
        if c.parent is None:
            lines.append(f"create_clock -name {c.name} -period {period:.3f} [get_ports {c.name}]")
        else:
            lines.append(
                f"create_generated_clock -name {c.name} -source [get_ports {c.parent}] "
                f"-divide_by {c.divide_by} -multiply_by {c.multiply_by} [get_pins {c.name}_clk]"
            )
        grp = c.async_group or c.name
        groups.setdefault(grp, []).append(c.name)
    if len(groups) > 1:
        gstr = " ".join(f"-group [list {' '.join(v)}]" for v in groups.values())
        lines.append(f"set_clock_groups -asynchronous {gstr}")
    for a in snap.adapters:
        if any("mkBusAsyncBridge" in str(x) for x in a.get("insert", ())):
            lines.append(f"set_max_delay -datapath_only 5.0 -from [get_cells *{a['edge']}*] # Gray CDC skew bound")
    return "\n".join(lines) + "\n"


def emit_upf(snap: SolvedSnapshot) -> str:
    lines = [f"# Generated IEEE 1801 UPF for {snap.chip}", "upf_version 2.1"]
    for p in snap.powers:
        lines.append(f"create_power_domain {p.name}")
        lines.append(f"create_supply_net VDD_{p.name} -domain {p.name}")
        lines.append(f"create_supply_net VSS_{p.name} -domain {p.name}")
        if p.switchable:
            lines.append(
                f"set_isolation iso_{p.name} -domain {p.name} -clamp_value {p.isolation_clamp} "
                f"-isolation_supply_set ss_aon -location parent"
            )
            lines.append(f"create_power_switch sw_{p.name} -domain {p.name} -control_port {{pwr_en pmu_pwr_on}}")
    return "\n".join(lines) + "\n"
