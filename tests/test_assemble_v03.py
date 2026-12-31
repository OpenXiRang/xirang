import pathlib
import pytest
import yaml

from xirang.back.sv import Port
from xirang.core.manifest import Bad, Pkg
from xirang.core.resolve import resolve
from xirang.gen.assemble import assemble_bundle
from xirang.gen.wrap import wrap


def _write_pkg(root: pathlib.Path, name: str, ip: dict, regmap: dict | None = None):
    d = root / name
    (d / "hwsrc").mkdir(parents=True, exist_ok=True)
    (d / "ip.yaml").write_text(yaml.safe_dump(ip, sort_keys=False), encoding="utf-8")
    if regmap is not None:
        (d / "regmap.yaml").write_text(yaml.safe_dump(regmap, sort_keys=False), encoding="utf-8")
    return d


def _leaf_ip(name: str, bus: str = "apb4", irqs=None):
    return {
        "name": name, "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "contract": {
            "version": 1,
            "ctrl": {"shape": "flat", "aw": 8, "dw": 32},
            "irq": irqs if irqs is not None else [{"name": "irq", "kind": "level"}],
        },
        "emit": [
            {"kind": "bsv", "package": name.capitalize(), "module": f"mk{name.capitalize()}",
             "config_type": f"{name.capitalize()}Cfg", "interface": f"{name.capitalize()}Ifc",
             "ctrl": "regs",
             "pins": [{"name": "pins", "type": f"{name.capitalize()}Pins"}]},
            {"kind": "verilog-flat", "bus": bus},
        ],
    }


@pytest.mark.parametrize("bus,pkg_imp,pins_t", [
    ("axi4-lite", "import Axi4Lite::*;", "Axi4LiteSlavePins#(8, 32)"),
    ("wishbone", "import Wishbone::*;", "WbSlavePins#(8, 32)"),
    ("tl-ul", "import Tilelink::*;", "TlulSlavePins#(8, 32, 4)"),
])
def test_multi_bus_wrap(tmp_path: pathlib.Path, bus: str, pkg_imp: str, pins_t: str):
    d = _write_pkg(tmp_path, "uart", _leaf_ip("uart", bus=bus))
    pkg = Pkg(d)
    res = resolve("uart", [tmp_path])
    txt = wrap(pkg, res.instances[0].values)
    assert pkg_imp in txt
    assert pins_t in txt


def test_instance_when_and_exports_closure(tmp_path: pathlib.Path):
    _write_pkg(tmp_path, "gpio", _leaf_ip("gpio"), {"base": 0x1000, "size": 0x100})
    _write_pkg(tmp_path, "uart", _leaf_ip("uart"), {"base": 0x2000, "size": 0x100})
    soc_ip = {
        "name": "soc", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "bus": "apb4",
        "chip": {"has_uart": False},
        "instances": [
            {"name": "g0", "of": "gpio", "addr": 0x1000},
            {"name": "u0", "of": "uart", "addr": 0x2000, "when": {"has_uart": True}},
        ],
        "exports": {
            "pins": [{"from": "g0.pins", "as": "gpio_ext"}],
        },
    }
    _write_pkg(tmp_path, "soc", soc_ip)
    pkgs = {n: Pkg(tmp_path / n) for n in ("gpio", "uart", "soc")}
    res = resolve("soc", [tmp_path])
    assert [i.name for i in res.instances] == ["g0"]
    txt, _, _ = assemble_bundle(res, pkgs, "Soc")
    assert "interface GpioPins gpio_ext;" in txt
    assert "u0" not in txt


def test_exports_wire_closure_rejects_unhandled_pin(tmp_path: pathlib.Path):
    _write_pkg(tmp_path, "gpio", _leaf_ip("gpio"), {"base": 0x1000, "size": 0x100})
    soc_ip = {
        "name": "soc", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "bus": "apb4",
        "instances": [{"name": "g0", "of": "gpio", "addr": 0x1000}],
        "exports": {"pins": []},
    }
    _write_pkg(tmp_path, "soc", soc_ip)
    pkgs = {n: Pkg(tmp_path / n) for n in ("gpio", "soc")}
    res = resolve("soc", [tmp_path])
    with pytest.raises(Bad, match="XR-WIRE-002"):
        assemble_bundle(res, pkgs, "Soc")


def test_structured_connect_and_reject_raw_expr_in_v03(tmp_path: pathlib.Path):
    _write_pkg(tmp_path, "gpio", _leaf_ip("gpio"), {"base": 0x1000, "size": 0x100})
    _write_pkg(tmp_path, "uart", _leaf_ip("uart"), {"base": 0x2000, "size": 0x100})
    bad_soc = {
        "name": "soc", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "bus": "apb4",
        "instances": [
            {"name": "g0", "of": "gpio", "addr": 0x1000},
            {"name": "u0", "of": "uart", "addr": 0x2000},
        ],
        "connect": [{"to": "u0.rx", "args": ["a && b"]}],
        "exports": ["g0.pins", "u0.pins"],
    }
    _write_pkg(tmp_path, "soc", bad_soc)
    pkgs = {n: Pkg(tmp_path / n) for n in ("gpio", "uart", "soc")}
    res = resolve("soc", [tmp_path])
    with pytest.raises(Bad, match="XR-SPEC-001"):
        assemble_bundle(res, pkgs, "Soc")


def test_multi_irq_expansion(tmp_path: pathlib.Path):
    _write_pkg(
        tmp_path, "mac",
        _leaf_ip("mac", irqs=[{"name": "rx_irq", "kind": "level"}, {"name": "tx_irq", "kind": "level"}]),
        {"base": 0x1000, "size": 0x100},
    )
    soc_ip = {
        "name": "soc", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "bus": "apb4",
        "instances": [{"name": "m0", "of": "mac", "addr": 0x1000}],
        "exports": ["m0.pins"],
    }
    _write_pkg(tmp_path, "soc", soc_ip)
    pkgs = {n: Pkg(tmp_path / n) for n in ("mac", "soc")}
    res = resolve("soc", [tmp_path])
    txt, _, _ = assemble_bundle(res, pkgs, "Soc")
    assert "method Bit#(2) irqs;" in txt
    assert "irqv[0] = m0.rx_irq;" in txt
    assert "irqv[1] = m0.tx_irq;" in txt


def test_foreign_blackbox_instantiated_in_assembly(tmp_path: pathlib.Path):
    _write_pkg(tmp_path, "gpio", _leaf_ip("gpio"), {"base": 0x1000, "size": 0x100})
    cpu_dir = tmp_path / "extcpu"
    (cpu_dir / "rtl").mkdir(parents=True)
    (cpu_dir / "rtl" / "extcpu.v").write_text("module extcpu_top; endmodule\n", encoding="utf-8")
    cpu_ip = {
        "name": "extcpu", "version": "0.1.0", "spec": "0.3", "kind": "ip", "lang": "verilog",
        "contract": {"version": 1, "ctrl": {"shape": "none"}},
        "emit": [{
            "kind": "foreign", "lang": "verilog", "top": "extcpu_top",
            "rtl": ["rtl/extcpu.v"],
            "clock": {"port": "clk"}, "reset": {"port": "rst_n", "active": "low"},
            "ports": [
                {"endpoint": "bus", "kind": "transaction", "role": "manager",
                 "profile": "wishbone", "prefix": "wb_"},
            ],
        }],
    }
    (cpu_dir / "ip.yaml").write_text(yaml.safe_dump(cpu_ip, sort_keys=False), encoding="utf-8")
    soc_ip = {
        "name": "soc", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "bus": "apb4",
        "instances": [
            {"name": "cpu0", "of": "extcpu"},
            {"name": "g0", "of": "gpio", "addr": 0x1000},
        ],
        "exports": ["g0.pins"],
    }
    _write_pkg(tmp_path, "soc", soc_ip)
    pkgs = {n: Pkg(tmp_path / n) for n in ("gpio", "extcpu", "soc")}
    res = resolve("soc", [tmp_path])
    ports = {
        "cpu0": {
            "wb_cyc_i": Port("wb_cyc_i", "in", 1),
            "wb_stb_i": Port("wb_stb_i", "in", 1),
            "wb_we_i": Port("wb_we_i", "in", 1),
            "wb_adr_i": Port("wb_adr_i", "in", 32),
            "wb_dat_i": Port("wb_dat_i", "in", 32),
            "wb_sel_i": Port("wb_sel_i", "in", 4),
            "wb_ack_o": Port("wb_ack_o", "out", 1),
            "wb_err_o": Port("wb_err_o", "out", 1),
            "wb_stall_o": Port("wb_stall_o", "out", 1),
            "wb_dat_o": Port("wb_dat_o", "out", 32),
        }
    }
    txt, extra, frtl = assemble_bundle(res, pkgs, "Soc", foreign_ports=ports)
    assert "ExtcpuBvi.bsv" in extra
    assert "import ExtcpuBvi::*;" in txt
    assert "mkWbAdopt(busView(cpu0.bus))" in txt
    assert any(p.name == "extcpu.v" for p in frtl)
