"""Comprehensive verification for all 15 xirang v0.5.0 modules and XR-* safety gates."""
from __future__ import annotations

from xirang.lsp import handle_rpc
from xirang.tui import BudgetViewModel, TargetBudget
from xirang.back.dft_gls import ScanAtpgResult, build_scan_replay_tb
from xirang.back.probe_io import LoopbackSimTransport
from xirang.core.ams_model import ClockDomainIR, MacroViews, PadSlotIR, PowerDomainIR, SolvedSnapshot
from xirang.flow.probe import RegField, SymbolicProbe
from xirang.gen.macro_parity import check_macro_parity
from xirang.gen.padring_emit import emit_padring_def, emit_padring_sv
from xirang.out.bsdl_kicad import emit_ballmap_csv, emit_bsdl, emit_kicad_sym
from xirang.out.sdc_upf import emit_sdc, emit_upf
from xirang.out.shoumu import EmbassyRsBackend, LinuxDrvBackend, ZephyrDrvBackend, emit_qemu_dev, emit_renode_cs, emit_verilator_dpi
from xirang.solve.cdc_rdc_power import GraphEdge, check_padring_sso, check_power_isolation, solve_cdc_then_sched, validate_clock_tree
from xirang.solve.diplomacy_fp import BusSpec, negotiate_xbar


def test_macro_views_and_parity() -> None:
    mv = MacroViews("pll", "pll.v", "pll.sv", "pll.lib", "pll.lef", "pll.gds", "pll.sp")
    assert len(mv.required_paths()) == 6
    v = "module pll(input clk, output out);"
    lib = 'cell(pll) { pin(clk) {} pin(out) {} pg_pin(VDD) {} pg_pin(VSS) {} }'
    lef = "MACRO pll\n  PIN clk\n  PIN out\n  PIN VDD\n  PIN VSS\nEND pll"
    sp = ".subckt pll clk out VDD VSS\n.ends"
    assert check_macro_parity(v, lib, lef, sp) == []
    bad_sp = ".subckt pll clk out VDD\n.ends"
    errs = check_macro_parity(v, lib, lef, bad_sp)
    assert len(errs) == 1 and "VSS" in errs[0]


def test_diplomacy_lossless_negotiation() -> None:
    m0 = BusSpec(aw=32, dw=64, id_w=2, max_burst=16, clk_id="cpu")
    m1 = BusSpec(aw=32, dw=32, id_w=1, max_burst=4, clk_id="cpu")
    t0 = BusSpec(aw=32, dw=32, id_w=1, max_burst=1, clk_id="periph")
    xbar, plans = negotiate_xbar([m0, m1], [t0])
    assert xbar.dw == 64 and xbar.id_w == 3
    t_plan = plans[-1]
    assert any("mkBusAsyncBridge" in op for op in t_plan.insert)
    assert any("mkWidthConv" in op for op in t_plan.insert)
    assert any("mkBurstSplit" in op for op in t_plan.insert)
    assert any("mkRobTracker" in op for op in t_plan.insert)


def test_cdc_before_sched_no_redundant_cut() -> None:
    node_clk = {"a": "c0", "b": "c1", "c": "c0"}
    edges = [
        GraphEdge("a", "b", True),
        GraphEdge("b", "a", True),
        GraphEdge("a", "c", True),
        GraphEdge("c", "a", True),
    ]
    async_br, cuts = solve_cdc_then_sched(node_clk, edges)
    assert set(async_br) == {("a", "b"), ("b", "a")}
    assert ("a", "b") not in cuts and ("b", "a") not in cuts
    assert len(cuts) == 1


def test_power_iso_and_sso_and_clocks() -> None:
    pds = [PowerDomainIR("aon", 1200, False), PowerDomainIR("npu", 900, True)]
    assert check_power_isolation(pds, [("npu", "aon", True, True)]) == []
    errs = check_power_isolation(pds, [("npu", "aon", False, False)])
    assert len(errs) == 2
    pads = [
        PadSlotIR("clk", "north", "input"),
        PadSlotIR("o0", "south", "output"),
        PadSlotIR("vdd0", "east", "power"),
        PadSlotIR("vss0", "west", "ground"),
    ]
    assert check_padring_sso(pads) == []
    assert validate_clock_tree([ClockDomainIR("sys", 100.0), ClockDomainIR("cpu", 200.0, "sys", 1, 2)]) == []


def test_padring_sdc_upf_bsdl_kicad() -> None:
    pads = [
        PadSlotIR("clk", "north", "input"),
        PadSlotIR("gpio0", "south", "bidir"),
        PadSlotIR("vdd", "east", "power"),
        PadSlotIR("vss", "west", "ground"),
    ]
    snap = SolvedSnapshot(
        chip="xr_demo",
        clocks=(ClockDomainIR("sys", 100.0, async_group="g0"), ClockDomainIR("usb", 48.0, async_group="g1")),
        powers=(PowerDomainIR("aon", 1200, False), PowerDomainIR("sw", 1200, True)),
        pads=tuple(pads),
        adapters=({"edge": "cpu->usb", "insert": ("mkBusAsyncBridge(cpu->usb)",)},),
    )
    assert "module xr_demo_padring" in emit_padring_sv("xr_demo", pads)
    assert "DESIGN xr_demo_padring" in emit_padring_def("xr_demo", pads)
    sdc = emit_sdc(snap)
    assert "set_clock_groups -asynchronous" in sdc and "set_max_delay -datapath_only" in sdc
    assert "set_isolation iso_sw" in emit_upf(snap)
    assert "BOUNDARY_LENGTH" in emit_bsdl(snap)
    assert "A1,clk" in emit_ballmap_csv(snap)
    assert "kicad_symbol_lib" in emit_kicad_sym(snap)


def test_shoumu_v2_and_probe_safe_w1c() -> None:
    regs = [("ctrl", 0x00, "rw"), ("status", 0x04, "w1c")]
    assert "AtomicWaker" in EmbassyRsBackend().emit("Uart", regs, with_tests=True)["uart_embassy.rs"]
    assert "platform_driver" in LinuxDrvBackend().emit("Uart", regs)["uart.c"]
    assert "DT_DRV_COMPAT" in ZephyrDrvBackend().emit("Uart", regs)["uart_zephyr.c"]
    assert "0x58520001u" in emit_qemu_dev("Uart", regs)
    assert "ReadDoubleWord" in emit_renode_cs("Uart", regs)
    assert "uart_dpi_read" in emit_verilator_dpi("Uart", regs)
    with LoopbackSimTransport({0x1000: 0b10101}) as t:
        pr = SymbolicProbe(t, {"uart.ctrl": (0x1000, {"en": RegField("en", 0, 1, "rw"), "irq": RegField("irq", 2, 1, "w1c"), "mode": RegField("mode", 4, 1, "rw")})})
        nxt = pr.write_field("uart.ctrl", "en", 0)
        # Bit 2 (w1c irq) must be written 0, bit 4 (rw mode) preserved!
        assert nxt == 0b10000
        assert pr.ber_upper_bound(0, 1000) == 0.003


def test_dft_gls_tui_and_lsp() -> None:
    atpg = ScanAtpgResult(scan_chains=4, total_faults=100, detected_faults=97)
    assert atpg.meets_gate(95.0)
    assert "SCAN_REPLAY_OK" in build_scan_replay_tb("top", 8, 0xA5)
    vm = BudgetViewModel("soc-mcu", [
        TargetBudget("pdkics55", "um2", 42000.0, 2.1, 100.0, 48, 66),
        TargetBudget("pdksky130", "um2", 95000.0, 3.4, 50.0, 48, 66),
        TargetBudget("pdkihp130", "um2", 88000.0, 2.9, 80.0, 48, 66),
        TargetBudget("fpgatarget", "LUT4", 2100.0, 12.0, 50.0, 48, 73),
    ])
    assert "pdkics55" in vm.render_ansi()
    page = vm.export_html()
    assert 'data-theme="system"' in page and "sessionStorage" in page and "user-select:none" in page
    assert "scrollbar-width:thin" in page and "@supports not selector(::-webkit-scrollbar)" in page
    assert "<svg xmlns=" in page
    rsp = handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert rsp is not None and rsp["result"]["capabilities"]["hoverProvider"] is True
    assert handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "textDocument/completion"})["result"]
    assert handle_rpc({"jsonrpc": "2.0", "id": 3, "method": "textDocument/hover"})["result"]
