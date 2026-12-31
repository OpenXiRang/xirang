"""xrspec v2.0 与息壤 v3 十大边界契约综合验证（含形式化不变量与变异必杀用例）。"""
import graphlib
import io
import json
import pathlib
import tarfile
import yaml
import pytest

from xirang.cli import main as cli_main
from xirang.area.check import falsify_upper_bound
from xirang.area.price import price_target
from xirang.core import ext
from xirang.core.lock import resolve_deps
from xirang.core.manifest import Bad, LANGS, Pkg
from xirang.core.schema import export_schemas
from xirang.gen.check import check_dip_purity, check_rdl_reset_readback, check_tech_purity
from xirang.gen.polyglot import emit_abi_header
from xirang.gen.regmap import generate as gen_regmap
from xirang.out import importers
from xirang.out.shoumu import render_bundle
from xirang.out.target import Ctx
from xirang.solve.noc import verify_vc_stratification
from xirang.solve.sched import PortSigma, analyze_comb_loops


def _write_pkg(root: pathlib.Path, doc: dict, *, files: dict[str, str] | None = None) -> pathlib.Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "ip.yaml").write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    for rel, content in (files or {}).items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return root


def test_zero_cycle_structure_dag():
    import test_structure
    edges = test_structure.graph()
    assert not edges["core"]
    assert edges["solve"] <= {"core"}
    assert test_structure.main() == 0


def test_universal_dual_mode_and_eleven_languages(tmp_path: pathlib.Path):
    sv_dir = _write_pkg(
        tmp_path / "ext_sv",
        {"name": "ext_sv", "version": "0.1.0", "spec": "2.0", "kind": "ip", "mode": "universal", "lang": "sv"},
        files={"hwsrc/top.sv": "module top; endmodule\n"},
    )
    pkg = Pkg(sv_dir)
    assert pkg.mode == "universal"

    mixed_dir = _write_pkg(
        tmp_path / "mix",
        {
            "name": "mix",
            "version": "0.1.0",
            "spec": "2.0",
            "kind": "ip",
            "lang": ["verilog", "bsv"],
            "contract": {"version": 1, "ctrl": {"shape": "flat", "aw": 10, "dw": 32}},
        },
        files={"hwsrc/a.v": "module a; endmodule\n", "hwsrc/B.bsv": "package B; endpackage\n"},
    )
    mpkg = Pkg(mixed_dir)
    assert mpkg.mode == "waist"
    assert len(LANGS) == 11
    for lang in sorted(LANGS):
        hdr = emit_abi_header(mpkg, lang)
        assert hdr.strip(), f"empty ABI header for {lang}"

    out_sv = tmp_path / "abi" / "mix_if.sv"
    rc = cli_main(["-p", str(tmp_path), "abi", "mix", "--lang", "sv", "-o", str(out_sv)])
    assert rc == 0
    assert "interface mix_abi_if" in out_sv.read_text(encoding="utf-8")


def test_eleven_extension_points_and_doctor(capsys):
    reg = ext.Registry()
    fab = ext.FabricSpec(name="mesh2d", topology="mesh", coherent=True)
    reg.register_fabric(fab)
    with pytest.raises(Bad, match="XR-PLUG-002"):
        reg.register_fabric(fab)
    reg.register_fabric(ext.FabricSpec(name="mesh2d", topology="torus", coherent=True), override=True)
    assert reg.fabrics["mesh2d"].topology == "torus"

    sock = ext.SocketSpec(name="custom-s", kind="core", tier="S")
    tgt = ext.TargetSpec(name="custom-tgt", kind="fpga")
    reg.register_socket(sock)
    reg.register_target(tgt)
    assert "mesh2d" in reg.fabrics and "custom-s" in reg.sockets and "custom-tgt" in reg.targets

    capsys.readouterr()
    assert cli_main(["doctor", "--plugins"]) == 0
    out = capsys.readouterr().out
    for ep in ("drivers", "buses", "profiles", "fabrics", "sockets", "targets", "exporters", "importers", "backends", "checks", "hooks"):
        assert ep in out


def test_xr_sched_003_comb_loop_and_cut_point_mutation(tmp_path: pathlib.Path):
    clean = analyze_comb_loops(
        {"cpu": {"dbus": PortSigma(req_to_rdy=False)}, "uart": {"ctrl": PortSigma(req_to_rdy=True)}},
        [{"from": "cpu.dbus", "to": "uart.ctrl"}],
    )
    assert clean.ok and clean.cuts == ()

    # Mutation: CPU dbus combinational-reads ready to drive req -> G0021 cycle across link
    nodes = {
        "cpu": {"dbus": PortSigma(req_to_rdy=False, rdy_to_req=True)},
        "uart": {"ctrl": PortSigma(req_to_rdy=True)},
    }
    edges = [{"from": "cpu.dbus", "to": "uart.ctrl"}]
    bad = analyze_comb_loops(nodes, edges)
    assert not bad.ok
    assert any(d["code"] == "XR-SCHED-003" for d in bad.diagnostics)
    assert bad.cuts

    # Prove removing returned cut points eliminates every cycle
    adj = {}
    from xirang.solve.sched import _normalize_graph
    raw_adj, _ = _normalize_graph(nodes, edges)
    for u, vs in raw_adj.items():
        adj[u] = set(vs)
    for u, v in bad.cuts:
        adj[u].discard(v)
    graphlib.TopologicalSorter(adj).prepare()

    # End-to-end CLI solve test with mutated sched.sigma
    _write_pkg(tmp_path / "pdk", {"name": "simbehav", "version": "0.1.0", "spec": "2.0", "kind": "target", "provides": ["tech.sram"]})
    _write_pkg(tmp_path / "cpu", {
        "name": "cpu", "version": "0.1.0", "spec": "2.0", "kind": "ip",
        "socket": {"kind": "core", "tier": "M"},
        "sched": {"sigma": {"dbus": {"rdy_to_req": True}}},
    })
    _write_pkg(tmp_path / "uart", {
        "name": "uart", "version": "0.1.0", "spec": "2.0", "kind": "ip",
        "sched": {"sigma": {"ctrl": {"req_to_rdy": True}}},
    })
    _write_pkg(tmp_path / "soc", {
        "name": "soc", "version": "0.1.0", "spec": "2.0", "bus": "apb4",
        "instances": [{"name": "c0", "of": "cpu"}, {"name": "u0", "of": "uart", "addr": 0x10000000}],
        "connect": [{"from": "c0.dbus", "to": "u0.ctrl"}],
    })
    assert cli_main(["-p", str(tmp_path), "solve", "soc"]) == 1


def test_xr_noc_001_vc_stratification():
    assert verify_vc_stratification({"coherent": False, "sink_drain": True, "vc_classes": {"Req": 0, "Resp": 1}}) == []
    assert verify_vc_stratification(
        {"coherent": True, "sink_drain": True, "vc_classes": {"Req": 0, "Probe": 1, "Grant": 2, "Finish": 3}}
    ) == []

    for bad_spec in (
        {"coherent": False, "sink_drain": True, "vc_classes": {"Req": 0, "Resp": 0}},
        {"coherent": False, "sink_drain": True, "vc_classes": {"Req": 1, "Resp": 0}},
        {"coherent": True, "sink_drain": False, "vc_classes": {"Req": 0, "Probe": 1, "Grant": 2, "Finish": 3}},
        {"coherent": True, "sink_drain": True, "vc_classes": {"Req": 0, "Probe": 2, "Grant": 1, "Finish": 3}},
        {"coherent": False, "sink_drain": True, "vc_classes": {"Req": 0, "Resp": 1}, "cdg_edges": [["N", "E"], ["E", "N"]]},
    ):
        errs = verify_vc_stratification(bad_spec)
        assert errs and all(e["code"] == "XR-NOC-001" for e in errs)


def test_tech_abi_and_price_abi_leave_one_out(tmp_path: pathlib.Path):
    # Concrete PDK macro inside kind: ip triggers XR-TECH-001, inside kind: target passes
    ip_dir = _write_pkg(
        tmp_path / "sramip",
        {
            "name": "sramip",
            "version": "0.1.0",
            "spec": "2.0",
            "kind": "ip",
            "requires": ["tech.sram"],
            "params": {"n": {"type": "int", "default": 4, "range": [1, 16]}},
            "emit": [{"kind": "bsv", "package": "SramIp", "module": "mkSramIp", "config_type": "SramCfg", "interface": "SramIfc"}],
        },
        files={
            "hwsrc/SramIp.bsv": "package SramIp; module mkInner(Empty); let u <- ics55_sram_1p; endmodule endpackage\n",
            "price/pdksky130.yaml": yaml.safe_dump({
                "target": "pdksky130",
                "metric": "um2",
                "base": {"fixed": 100.0, "per": "n", "k": 10.0},
                "margin": 0.05,
                "error": {"sign": "over", "bound": 0.1},
                "measured": [
                    {"at": {"n": 4}, "um2": 140.0},
                    {"at": {"n": 8}, "um2": 185.0},
                ],
            }),
            "price/fpgatarget.yaml": yaml.safe_dump({
                "target": "fpgatarget",
                "metrics": {
                    "lut": {"base": {"fixed": 20.0, "per": "n", "k": 2.0}, "margin": 0.1},
                    "bram": {"base": {"fixed": 1.0}},
                },
            }),
        },
    )
    pkg = Pkg(ip_dir)
    assert any("XR-TECH-001" in m for m in check_tech_purity(pkg))
    assert cli_main(["-p", str(tmp_path), "lint", "sramip"]) == 1

    sky = price_target(pkg, {"n": type("V", (), {"value": 4})()}, target="pdksky130")
    assert sky["metric"] == "um2" and sky["um2"] == 140.0
    fpga = price_target(pkg, {"n": type("V", (), {"value": 4})()}, target="fpgatarget")
    assert fpga["metrics"]["bram"] == 1.0 and abs(fpga["metrics"]["lut"] - 30.8) < 1e-6

    # Leave-one-out passes with 0.05 margin (pred(4)=147>=140, pred(8)=189>=185)
    assert falsify_upper_bound(pkg, target="pdksky130") == []

    # Mutate measured row above upper-bound prediction -> must trigger XR-PRICE-001
    (ip_dir / "price/pdksky130.yaml").write_text(yaml.safe_dump({
        "target": "pdksky130",
        "metric": "um2",
        "base": {"fixed": 100.0, "per": "n", "k": 10.0},
        "margin": 0.01,
        "error": {"sign": "over"},
        "measured": [{"at": {"n": 8}, "um2": 240.0}],
    }), encoding="utf-8")
    errs = falsify_upper_bound(pkg, target="pdksky130")
    assert errs and "XR-PRICE-001" in errs[0]

    tgt_dir = _write_pkg(
        tmp_path / "pdkics55",
        {"name": "pdkics55", "version": "0.1.0", "spec": "2.0", "kind": "target", "provides": ["tech.sram"]},
        files={"hwsrc/Ics55Sram.bsv": "package Ics55Sram; module mkIcs55(Empty); let u <- ics55_sram_1p; endmodule endpackage\n"},
    )
    assert check_tech_purity(Pkg(tgt_dir)) == []


def test_dip_purity_deps_vs_dev_deps(tmp_path: pathlib.Path):
    _write_pkg(tmp_path / "amba", {"name": "amba", "version": "0.1.0", "spec": "2.0", "kind": "library"})
    bad_dir = _write_pkg(tmp_path / "bad_leaf", {
        "name": "bad_leaf", "version": "0.1.0", "spec": "2.0", "kind": "ip",
        "deps": {"amba": "*"},
    })
    assert any("XR-DIP-001" in m for m in check_dip_purity(Pkg(bad_dir)))
    assert cli_main(["-p", str(tmp_path), "lint", "bad_leaf"]) == 1

    good_dir = _write_pkg(tmp_path / "good_leaf", {
        "name": "good_leaf", "version": "0.1.0", "spec": "2.0", "kind": "ip",
        "dev_deps": {"amba": "*"},
    })
    gpkg = Pkg(good_dir)
    assert check_dip_purity(gpkg) == []
    assert cli_main(["-p", str(tmp_path), "lint", "good_leaf"]) == 0
    pkgs = {"amba": Pkg(tmp_path / "amba"), "good_leaf": gpkg}
    assert set(resolve_deps(gpkg, pkgs, include_dev=False)) == {"good_leaf"}
    assert set(resolve_deps(gpkg, pkgs, include_dev=True)) == {"good_leaf", "amba"}


def test_rdl_reset_readback_positive_and_mutation(tmp_path: pathlib.Path):
    ipd = _write_pkg(
        tmp_path / "demo",
        {"name": "demo", "version": "0.1.0", "spec": "2.0", "kind": "ip",
         "contract": {"version": 1, "ctrl": {"shape": "flat", "aw": 8, "dw": 32}},
         "emit": [{"kind": "bsv", "package": "Demo", "module": "mkDemo", "config_type": "DemoCfg", "interface": "DemoIfc"}]},
        files={"regmap.yaml": yaml.safe_dump({
            "ip": "demo", "contract": {"aw": 8, "dw": 32}, "base": "0x10000000", "size": "0x100",
            "regs": [{"name": "ctrl", "offset": "0x0", "fields": [{"name": "val", "width": 8, "sw": "rw", "hw": "r", "reset": 5}]}],
        })},
    )
    pkg = Pkg(ipd)
    gen_regmap(pkg, tmp_path / "hw", tmp_path / "sw")
    regs_bsv = tmp_path / "hw/DemoRegs.bsv"
    assert check_rdl_reset_readback(pkg, regs_bsv) == []

    # Mutate reset constant in generated RTL and assert XR-GEN-001 catches drift
    mutated = regs_bsv.read_text(encoding="utf-8").replace("mkReg(5)", "mkReg(0)")
    regs_bsv.write_text(mutated, encoding="utf-8")
    drift = check_rdl_reset_readback(pkg, regs_bsv)
    assert drift and "XR-GEN-001" in drift[0]


def test_shoumu_sdk_and_ecosystem_importers(tmp_path: pathlib.Path):
    schemas = export_schemas()
    assert "price.schema.json" in schemas and "dev_deps" in schemas["ip.schema.json"]["properties"]

    # ShouMu SDK bundle check
    from xirang.core.resolve import resolve
    _write_pkg(tmp_path / "uart", {
        "name": "uart", "version": "0.1.0", "spec": "2.0", "kind": "ip",
        "contract": {"version": 1, "ctrl": {"shape": "flat", "aw": 8, "dw": 32}},
        "emit": [{"kind": "bsv", "package": "Uart", "module": "mkUart", "config_type": "UartCfg", "interface": "UartIfc"}],
    }, files={"regmap.yaml": yaml.safe_dump({
        "ip": "uart", "contract": {"aw": 8, "dw": 32}, "base": "0x10000000", "size": "0x100",
        "regs": [{"name": "data", "offset": "0x0", "fields": [{"name": "val", "width": 8, "sw": "rw", "hw": "r", "reset": 0}]}],
    })})
    _write_pkg(tmp_path / "soc", {
        "name": "soc", "version": "0.1.0", "spec": "2.0", "bus": "apb4",
        "instances": [{"name": "uart0", "of": "uart", "addr": 0x10000000}],
    })
    res = resolve("soc", [tmp_path])
    ctx = Ctx(res=res, pkgs={"uart": Pkg(tmp_path / "uart"), "soc": Pkg(tmp_path / "soc")})
    raw_tar = render_bundle(ctx)
    with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r:gz") as tf:
        names = set(tf.getnames())
    assert {
        "soc_bsp/include/soc.h",
        "soc_bsp/dts/soc.dts",
        "soc_bsp/svd/soc.svd",
        "soc_bsp/ld/soc.ld",
        "soc_bsp/CMakeLists.txt",
        "soc_bsp/rust/Cargo.toml",
        "soc_bsp/rust/build.rs",
        "soc_bsp/zig/build.zig",
        "soc_bsp/manifest.json",
    } <= names

    # Four ecosystem importers (Chipyard, LiteX, OpenTitan, PULP)
    cy = tmp_path / "cy.yaml"
    cy.write_text("ecosystem: chipyard\ncores:\n  - { name: rocket, xirang_repo: rocket }\n", encoding="utf-8")
    assert importers.import_chipyard(cy)["instances"] == [{"name": "rocket", "of": "rocket"}]

    lx = tmp_path / "csr.json"
    lx.write_text(json.dumps({"csr_bases": {"uart": 0xF0000000}, "csr_registers": {"rxtx": {"addr": 0xF0000000, "size": 1}}}), encoding="utf-8")
    assert importers.import_litex(lx)["regmap"]["regs"][0]["name"] == "rxtx"

    ot = tmp_path / "ot_gpio.hjson"
    ot.write_text("{ name: gpio, registers: [ { name: DATA_IN, offset: '0x0', fields: [ { name: val, bits: '31:0', swaccess: ro } ] } ] }", encoding="utf-8")
    assert importers.import_opentitan(ot)["regmap"]["regs"][0]["fields"][0]["sw"] == "r"

    pu = tmp_path / "Bender.yml"
    pu.write_text("package:\n  name: pulp_uart\nsources:\n  - rtl/uart.sv\n", encoding="utf-8")
    assert importers.import_pulp(pu)["emit"][0]["ports"][0]["profile"] == "obi"


def test_target_kind_library_driver_and_noprice(tmp_path):
    from xirang.area.check import noprice
    from xirang.core.resolve import resolve

    tdir = _write_pkg(tmp_path / "pdkdemo", {
        "name": "pdkdemo",
        "version": "0.1.0",
        "spec": "2.0",
        "kind": "target",
        "provides": ["tech.sram"],
    })
    tpkg = Pkg(tdir)
    assert tpkg.is_target
    assert tpkg.targets() == {"library": {"driver": "library"}}
    assert noprice(tpkg) == []

    _write_pkg(tmp_path / "soc", {
        "name": "soc",
        "version": "0.1.0",
        "spec": "2.0",
        "bus": "apb4",
        "instances": [{"name": "t0", "of": "pdkdemo"}],
    })
    with pytest.raises(Bad):
        resolve("soc", [tmp_path])


def test_annotate_workspace_target_price(tmp_path):
    import yaml
    from xirang.core.manifest import Pkg
    from xirang.core.model import Instance, Resolved
    from xirang.area.price import annotate

    tgt = tmp_path / "pdkics55"
    (tgt / "price").mkdir(parents=True)
    (tgt / "ip.yaml").write_text(yaml.safe_dump({
        "name": "pdkics55", "version": "0.1.0", "spec": "2.0",
        "kind": "target", "layer": "X-Target", "deps": {"xrabi": "^0.1"},
    }))
    (tgt / "price/pdkics55.yaml").write_text(yaml.safe_dump({
        "target": "pdkics55", "unit": "um2", "metric": "um2", "margin": 0.05,
        "entries": {"gpio": {"base": {"fixed": 1234.5}}},
    }))
    gpio = tmp_path / "gpio"
    gpio.mkdir()
    (gpio / "ip.yaml").write_text(yaml.safe_dump({
        "name": "gpio", "version": "0.2.0", "spec": "2.0",
        "kind": "ip", "layer": "L4",
    }))
    soc = tmp_path / "soc"
    soc.mkdir()
    (soc / "ip.yaml").write_text(yaml.safe_dump({
        "name": "soc", "version": "0.1.0", "spec": "2.0",
        "layer": "L6", "bus": "neutral",
    }))
    pkgs = {"pdkics55": Pkg(tgt), "gpio": Pkg(gpio), "soc": Pkg(soc)}
    res = Resolved(top="soc", bus="neutral", instances=[Instance(name="gpio0", of="gpio", values={})])
    annotate(res, pkgs, lenient=True)
    assert res.unpriced == []
    assert res.area_um2 == 1234.5


def test_sched_comb_loop_and_noc_vc_negative():
    from xirang.solve.noc import verify_vc_stratification
    from xirang.solve.sched import analyze_comb_loops

    # Positive acyclic graph passes XR-SCHED-003
    ok_rep = analyze_comb_loops(
        {"cpu": {"ctrl": {"req_to_rdy": False, "rdy_to_req": False}}},
        [{"from": "cpu.ctrl", "to": "mem.ctrl"}],
    )
    assert ok_rep.ok and ok_rep.cycles == ()

    # Negative combinational loop triggers XR-SCHED-003 and identifies cut points
    bad_rep = analyze_comb_loops(
        {
            "a": {"ctrl": {"req_to_rdy": True, "rdy_to_req": True}},
            "b": {"ctrl": {"req_to_rdy": True, "rdy_to_req": True}},
        },
        [{"from": "a.ctrl", "to": "b.ctrl"}],
    )
    assert not bad_rep.ok
    assert any(d["code"] == "XR-SCHED-003" for d in bad_rep.diagnostics)
    assert len(bad_rep.cuts) >= 1

    # Negative VC inversion triggers XR-NOC-001
    noc_ok = verify_vc_stratification(
        {"coherent": True, "sink_drain": True, "vc_classes": {"req": 0, "probe": 1, "grant": 2, "finish": 3}},
        ctx_name="noc_ok",
    )
    assert noc_ok == []
    noc_bad = verify_vc_stratification(
        {"coherent": True, "sink_drain": True, "vc_classes": {"req": 2, "probe": 1, "grant": 2, "finish": 3}},
        ctx_name="noc_bad",
    )
    assert any(d["code"] == "XR-NOC-001" for d in noc_bad)


def test_polyglot_drivers_and_dangling_foreign_inputs(tmp_path, monkeypatch):
    from xirang.back.polyglot_drivers import POLYGLOT_DRIVERS
    from xirang.back.sv import Port
    from xirang.back.tools import ToolError
    from xirang.core import ext
    from xirang.gen.check import check_driver_maturity
    from xirang.gen.foreign import check_dangling_inputs
    from xirang.gen.polyglot import emit_abi_header

    # All 4 previously planned drivers are now registered as integrated with build_fn
    for drv in POLYGLOT_DRIVERS:
        spec = ext.REGISTRY.drivers[drv.name]
        assert spec.maturity == "integrated"
        assert spec.build_fn is not None

    # All 11 PolyglotABI languages emit non-empty ABI headers
    p = _write_pkg(tmp_path / "demo_ip", {
        "name": "demo_ip", "version": "0.1.0", "spec": "2.0", "kind": "ip", "layer": "L4", "lang": "veryl",
        "contract": {"version": 1, "ctrl": {"shape": "flat", "aw": 12, "dw": 32}},
    })
    pkg = Pkg(p)
    assert check_driver_maturity(pkg) == []
    for lang in ("bsv", "bh", "verilog", "sv", "vhdl", "chisel", "spinal", "veryl", "amaranth", "clash", "circt"):
        hdr = emit_abi_header(pkg, lang, {})
        assert "demo_ip" in hdr or "DemoIp" in hdr

    # Planned driver without build_fn is still rejected by XR-DRV-001
    monkeypatch.setitem(ext.REGISTRY.drivers, "clash", ext.DriverSpec(name="clash", maturity="planned"))
    p2 = _write_pkg(tmp_path / "bad_lang", {
        "name": "bad_lang", "version": "0.1.0", "spec": "2.0", "kind": "ip", "layer": "L4", "lang": "clash",
    })
    assert any("XR-DRV-001" in msg for msg in check_driver_maturity(Pkg(p2)))

    # Missing external CLI raises ToolError cleanly instead of silent pass
    if not POLYGLOT_DRIVERS[0].available():
        with pytest.raises(ToolError):
            POLYGLOT_DRIVERS[0].elaborate(tmp_path, tmp_path / "out")

    # Dangling input check catches unwired foreign input ports
    ports = {
        "clk": Port("clk", "in", 1),
        "rst_n": Port("rst_n", "in", 1),
        "rx_data": Port("rx_data", "in", 8),
        "tx_data": Port("tx_data", "out", 8),
    }
    assert check_dangling_inputs(ports, {"rx_data"}, pkg_name="uart_fgn") == []
    errs = check_dangling_inputs(ports, set(), pkg_name="uart_fgn")
    assert len(errs) == 1 and "rx_data" in errs[0]


def test_l5_subsystem_flatten_assemble(tmp_path):
    from xirang.core.model import Instance, Resolved
    from xirang.gen.assemble import assemble

    uart = _write_pkg(tmp_path / "uart", {
        "name": "uart", "version": "0.1.0", "spec": "2.0", "kind": "ip", "layer": "L4",
        "emit": [{"kind": "bsv", "package": "Uart", "module": "mkUart", "config_type": "UartCfg", "interface": "UartIfc", "ctrl": "regs"}],
    })
    subsys = _write_pkg(tmp_path / "xrsubsys", {
        "name": "xrsubsys", "version": "0.1.0", "spec": "2.0", "layer": "L5", "bus": "neutral",
        "instances": [{"name": "uart0", "of": "uart", "addr": 0x1000}],
    })
    soc = _write_pkg(tmp_path / "soc_l5", {
        "name": "soc-l5", "version": "0.1.0", "spec": "2.0", "layer": "L6", "bus": "apb4",
        "connect": [{"to": "plat_uart0.tx_en", "args": ["True"]}],
    })
    pkgs = {"uart": Pkg(uart), "xrsubsys": Pkg(subsys), "soc-l5": Pkg(soc)}
    res = Resolved(
        top="soc-l5",
        bus="apb4",
        instances=[
            Instance(
                name="plat",
                of="xrsubsys",
                values={},
                addr=0x20000000,
                children=[Instance(name="uart0", of="uart", values={}, addr=0x1000)],
            ),
        ],
    )
    bsv = assemble(res, pkgs, "mkSocL5")
    assert "plat_uart0" in bsv
    assert "20001000" in bsv
    assert "plat_uart0.tx_en(True)" in bsv
