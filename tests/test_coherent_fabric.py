"""Tests for multi-protocol coherent Diplomacy negotiation and BSV fabric synthesis."""
from __future__ import annotations

from xirang.solve.coherent_fabric import emit_fabric_bsv, negotiate_coherent_fabric
from xirang.solve.diplomacy_fp import BusSpec, synthesize_adapter


def test_acelite_to_coh_and_qos_adapter():
    dma = BusSpec(aw=32, dw=64, id_w=4, max_burst=16, clk_id="io_clk", protocol="acelite", coherent=False, qos_w=4)
    hub = BusSpec(aw=40, dw=128, id_w=6, max_burst=8, clk_id="core_clk", protocol="coh", coherent=True, qos_w=4, atomic_cap="amocas")
    plan = synthesize_adapter("eth->hub", dma, hub)
    assert "mkBusAsyncBridge(io_clk->core_clk)" in plan.insert
    assert "mkWidthConv(64,128)" in plan.insert
    assert "mkBurstSplit(" in " ".join(plan.insert)
    assert "mkAceLiteToCohBridge" in plan.insert
    assert "mkQosArbiter(w=4)" in plan.insert


def test_negotiate_coherent_fabric_and_emit_bsv():
    c0 = BusSpec(aw=40, dw=64, id_w=4, max_burst=8, clk_id="core_clk", protocol="coh", coherent=True, qos_w=4, atomic_cap="amocas")
    c1 = BusSpec(aw=40, dw=64, id_w=4, max_burst=8, clk_id="core_clk", protocol="coh", coherent=True, qos_w=4, atomic_cap="amo")
    dma = BusSpec(aw=40, dw=128, id_w=4, max_burst=16, clk_id="io_clk", protocol="acelite", coherent=False, qos_w=4)
    l2 = BusSpec(aw=40, dw=128, id_w=4, max_burst=8, clk_id="core_clk", protocol="coh", coherent=True, qos_w=4, atomic_cap="amocas")
    dram = BusSpec(aw=40, dw=128, id_w=6, max_burst=8, clk_id="ddr_clk", protocol="axi4", coherent=False, qos_w=4)
    apb = BusSpec(aw=32, dw=32, id_w=0, max_burst=1, clk_id="pclk", protocol="apb4", coherent=False)

    plan = negotiate_coherent_fabric([c0, c1], [dma], l2, [apb], [dram])
    assert plan.hub_masters == 3
    assert plan.atomic_cap == "amocas"
    assert plan.qos_enabled is True
    assert plan.hub_spec.id_w == 6

    bsv = emit_fabric_bsv("FlagshipFabric", plan, sets=32, ways=4)
    assert "package FlagshipFabric;" in bsv
    assert "mkCohL2Hub" in bsv
    assert "mkAceLiteToCohBridge" in bsv
    assert "swmrOk" in bsv


def test_assemble_emits_coherent_fabric(tmp_path):
    import yaml
    from xirang.core.resolve import resolve
    from xirang.flow.coherent_build import assemble_coherent_bundle
    from xirang.ws import find

    for name, ip in [
        ("c0", {
            "name": "c0", "version": "0.1.0", "spec": "2.0", "kind": "ip", "layer": "L4",
            "contract": {"ctrl": {"shape": "none", "aw": 40, "dw": 64}},
            "socket": {"kind": "core", "tier": "A", "coherent": True},
            "emit": [{"kind": "bsv", "package": "C0", "module": "mkC0", "config_type": "C0Cfg", "interface": "C0Ifc"}],
        }),
        ("uart0", {
            "name": "uart0", "version": "0.1.0", "spec": "2.0", "kind": "ip", "layer": "L3b",
            "contract": {"ctrl": {"shape": "flat", "aw": 8, "dw": 64}},
            "emit": [{"kind": "bsv", "package": "Uart0", "module": "mkUart0", "config_type": "Uart0Cfg", "interface": "Uart0Ifc", "ctrl": "regs"}],
        }),
        ("cohdir", {
            "name": "cohdir", "version": "0.1.0", "spec": "2.0", "kind": "ip", "layer": "L5",
            "contract": {"ctrl": {"shape": "none", "aw": 40, "dw": 64}},
            "socket": {"kind": "coh_hub"},
            "emit": [{"kind": "bsv", "package": "Cohdir", "module": "mkCohdir", "config_type": "CohdirCfg", "interface": "CohdirIfc"}],
        }),
        ("soc", {
            "name": "soc", "version": "0.1.0", "spec": "2.0", "kind": "ip", "layer": "L6",
            "bus": "neutral",
            "contract": {"ctrl": {"shape": "flat", "aw": 40, "dw": 64}},
            "deps": {"c0": {"path": "../c0"}, "cohdir": {"path": "../cohdir"}, "uart0": {"path": "../uart0"}},
            "instances": [
                {"name": "core0", "of": "c0"},
                {"name": "hub0", "of": "cohdir"},
                {"name": "u0", "of": "uart0", "addr": 0x1000},
            ],
        }),
    ]:
        d = tmp_path / name
        d.mkdir()
        (d / "ip.yaml").write_text(yaml.safe_dump(ip, sort_keys=False), encoding="utf-8")
        if name == "uart0":
            (d / "regmap.yaml").write_text(yaml.safe_dump({
                "ip": "uart0", "contract": {"aw": 8, "dw": 64}, "base": "0x1000", "size": "0x100",
                "regs": [{"name": "ctrl", "offset": "0x0", "fields": [{"name": "en", "width": 1, "sw": "rw", "hw": "r", "reset": 0}]}],
            }, sort_keys=False), encoding="utf-8")

    pkgs = find.index([tmp_path])
    res = resolve("soc", [tmp_path])
    top_bsv, extra_bsv, _ = assemble_coherent_bundle(res, pkgs, "CohSoc")
    assert "CohSocCohFabric.bsv" in extra_bsv
    assert "mkCohL2Hub" in extra_bsv["CohSocCohFabric.bsv"]
    assert "Coherent fabric synthesized: CohSocCohFabric.bsv" in top_bsv
