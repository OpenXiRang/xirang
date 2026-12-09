import json
import pathlib
import subprocess
import pytest
import yaml

import xirang_out.export  # noqa: F401
from xirang_core.manifest import Bad
from xirang_core.profile import expand_pin_profile
from xirang_core.resolve import resolve
from xirang_out.target import Ctx, pick
from xirang_ws import find


def _mk_pkg(root: pathlib.Path, name: str, ip: dict):
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "ip.yaml").write_text(yaml.safe_dump(ip, sort_keys=False), encoding="utf-8")
    return d


def test_pin_profile_expansion():
    # 2 always-out, 2 always-in, 2 digital bidir, 2 bidir+ADC+DAC, 1 in-only ADC
    masks, modes = expand_pin_profile([
        {"count": 2, "mode": "out"},
        {"count": 2, "mode": "in"},
        {"count": 2, "mode": "bidir"},
        {"count": 2, "mode": "bidir-adc-dac"},
        {"count": 1, "mode": "adc"},
    ])
    assert masks["numPins"] == 9
    assert masks["outMask"] == 0b011110011
    assert masks["inMask"] == 0b111111100
    assert masks["adcMask"] == 0b111000000
    assert masks["dacMask"] == 0b011000000
    assert len(modes) == 9
    assert modes[0] == "out" and modes[6] == "bidir-adc-dac" and modes[8] == "adc"

    with pytest.raises(Bad, match="XR-PIN-002"):
        expand_pin_profile([{"pin": 2, "mode": "out"}, {"pin": 2, "mode": "in"}])


def test_multispace_dts_dtb_fdt_fit_and_pin_alloc(tmp_path):
    _mk_pkg(tmp_path, "cpu", {
        "name": "cpu", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "contract": {"ctrl": {"shape": "none", "aw": 12, "dw": 32}},
        "dt": {"node": "cpu", "compatible": ["riscv"]},
    })
    _mk_pkg(tmp_path, "ram", {
        "name": "ram", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "contract": {"ctrl": {"shape": "flat", "aw": 16, "dw": 32}},
        "dt": {"node": "memory", "size": 0x100000},
    })
    _mk_pkg(tmp_path, "plic", {
        "name": "plic", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "contract": {"ctrl": {"shape": "flat", "aw": 12, "dw": 32}},
        "dt": {"node": "interrupt-controller", "compatible": ["riscv,plic0"]},
    })
    _mk_pkg(tmp_path, "uart", {
        "name": "uart", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "contract": {"ctrl": {"shape": "flat", "aw": 8, "dw": 32},
                     "irq": [{"name": "irq", "kind": "level"}]},
        "emit": [{"kind": "bsv", "pins": [{"name": "pins", "type": "UartPins"}]}],
        "dt": {"node": "serial", "compatible": ["ns16550a"]},
    })
    _mk_pkg(tmp_path, "gpio", {
        "name": "gpio", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "contract": {"ctrl": {"shape": "flat", "aw": 8, "dw": 32}},
        "params": {
            "numPins": {"type": "int", "default": 16, "range": [1, 32]},
            "outMask": {"type": "int", "default": 0xFFFFFFFF, "range": [0, 0xFFFFFFFF]},
            "inMask": {"type": "int", "default": 0xFFFFFFFF, "range": [0, 0xFFFFFFFF]},
            "adcMask": {"type": "int", "default": 0, "range": [0, 0xFFFFFFFF]},
            "dacMask": {"type": "int", "default": 0, "range": [0, 0xFFFFFFFF]},
        },
        "features": {
            "adc": {"type": "bool", "default": False},
            "dac": {"type": "bool", "default": False},
        },
        "emit": [{"kind": "bsv", "pins": [{"name": "pins", "type": "GpioPins"}]}],
        "dt": {"node": "gpio", "compatible": ["tape-out,gpio"]},
    })
    _mk_pkg(tmp_path, "soc", {
        "name": "soc", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "bus": "apb4",
        "instances": [
            {"name": "core0", "of": "cpu"},
            {"name": "mem0", "of": "ram", "addr": 0x80000000},
            {"name": "plic0", "of": "plic", "addr": 0x0C000000},
            {"name": "uart0", "of": "uart", "addr": 0x10000000, "pins": {"pins": "20"}},
            {"name": "gpio0", "of": "gpio", "addr": 0x10001000,
             "with": {"pinProfile": [
                 {"count": 2, "mode": "out"},
                 {"count": 2, "mode": "in"},
                 {"count": 2, "mode": "bidir"},
                 {"count": 2, "mode": "bidir-adc-dac"},
             ]}},
            # PCIe space device reusing 0x10000000 without colliding with MMIO uart0
            {"name": "pcie_gpio", "of": "gpio", "space": "pcie", "bar": 0, "bdf": "00:01.0", "addr": 0x10000000},
        ],
        "connect": [{"from": "uart0.irq", "to": "plic0.sources[1]"}],
    })

    res = resolve("soc", [tmp_path])
    pkgs = find.load_all([tmp_path])
    ctx = Ctx(res=res, pkgs=pkgs, build=tmp_path)

    g0 = next(i for i in res.instances if i.name == "gpio0")
    assert g0.values["numPins"].value == 8
    assert g0.values["outMask"].value == 0b11110011
    assert g0.values["inMask"].value == 0b11111100
    assert g0.values["adc"].value is True and g0.values["dac"].value is True

    hw = json.loads(pick("hwinfo").render(ctx))
    assert hw["address_spaces"] == ["mmio", "pcie"]
    assert "gpio0" in hw["pin_profiles"]
    u_pin = next(p for p in hw["pinout"]["pins"] if p["net"] == "uart0_pins")
    assert u_pin["pin"] == "20" and u_pin["allocation"] == "explicit"
    g_pin = next(p for p in hw["pinout"]["pins"] if p["net"] == "gpio0_pins")
    assert g_pin["allocation"] == "auto" and g_pin["pin"] != "20"

    dts = pick("dts").render(ctx)
    assert 'stdout-path = "/soc/serial@10000000";' in dts
    assert "gpio-controller;" in dts
    assert "pcie@10000000" in dts and 'xirang,bdf = "00:01.0";' in dts

    dtb = pick("dtb").render(ctx)
    fdt = pick("fdt").render(ctx)
    assert dtb == fdt and dtb[:4] == b"\xd0\x0d\xfe\xed"

    dtb_path = tmp_path / "soc.dtb"
    dtb_path.write_bytes(dtb)
    dump = subprocess.run(["fdtdump", str(dtb_path)], capture_output=True, text=True, check=True)
    assert "stdout-path" in dump.stdout and "gpio-controller" in dump.stdout

    its = pick("its").render(ctx)
    assert 'type = "flat_dt";' in its and 'algo = "sha256";' in its
    fit = pick("fit").render(ctx)
    assert fit[:4] == b"\xd0\x0d\xfe\xed"
    fit_path = tmp_path / "soc.itb"
    fit_path.write_bytes(fit)
    mk = subprocess.run(["mkimage", "-l", str(fit_path)], capture_output=True, text=True, check=True)
    assert "OpenXiRang soc FIT image" in mk.stdout and "sha256" in mk.stdout


def test_explicit_pin_collision(tmp_path):
    _mk_pkg(tmp_path, "uart", {
        "name": "uart", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "contract": {"ctrl": {"shape": "flat", "aw": 8, "dw": 32}},
        "emit": [{"kind": "bsv", "pins": [{"name": "pins", "type": "UartPins"}]}],
    })
    _mk_pkg(tmp_path, "soc", {
        "name": "soc", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "bus": "apb4",
        "instances": [
            {"name": "u0", "of": "uart", "addr": 0x10000000, "pins": {"pins": "15"}},
            {"name": "u1", "of": "uart", "addr": 0x10001000, "pins": {"pins": "15"}},
        ],
    })
    res = resolve("soc", [tmp_path])
    ctx = Ctx(res=res, pkgs=find.load_all([tmp_path]), build=tmp_path)
    with pytest.raises(Bad, match="XR-PIN-001"):
        pick("hwinfo").render(ctx)
