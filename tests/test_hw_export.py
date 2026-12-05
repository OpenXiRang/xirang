import json
import pathlib
import yaml

import xirang_out.export  # noqa: F401
from xirang_core.resolve import resolve
from xirang_out.target import Ctx, pick
from xirang_ws import find


def _mk_pkg(root: pathlib.Path, name: str, ip: dict):
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "ip.yaml").write_text(yaml.safe_dump(ip, sort_keys=False), encoding="utf-8")
    return d


def test_hw_exports_and_dts_irq(tmp_path):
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
    (tmp_path / "pads.json").write_text(json.dumps({
        "schemaVersion": 1,
        "pads": [
            {"padNumber": 1, "pinNumber": 42, "net": "u0_pins", "direction": "bidirectional", "padCell": "tc_io_inout_pad"},
        ],
    }), encoding="utf-8")
    _mk_pkg(tmp_path, "soc", {
        "name": "soc", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "bus": "apb4",
        "pinout": {"package": "lqfp-14x14-128-p0.4", "from": "../pads.json"},
        "instances": [
            {"name": "plic0", "of": "plic", "addr": 0x0C000000},
            {"name": "u0", "of": "uart", "addr": 0x10000000},
        ],
        "connect": [{"from": "u0.irq", "to": "plic0.sources[3]"}],
    })

    res = resolve("soc", [tmp_path])
    pkgs = find.load_all([tmp_path])
    ctx = Ctx(res=res, pkgs=pkgs, build=tmp_path)

    svg = pick("svg").render(ctx)
    assert "<svg " in svg and "u0 : uart" in svg

    kicad = pick("kicad").render(ctx)
    assert "(kicad_symbol_lib" in kicad and '(number "42"' in kicad and "pads.json" in kicad

    pads = pick("pads").render(ctx)
    assert "ip_name,net_name,direction,pad_cell,note" in pads and "u0,u0_pins" in pads

    hwinfo = json.loads(pick("hwinfo").render(ctx))
    assert hwinfo["schema"] == "xirang-hwinfo/1"
    assert hwinfo["pinout"]["source"] == "pads.json"
    assert any(x["name"] == "uart" for x in hwinfo["sbom"])

    skill = pick("skill").render(ctx)
    assert "# soc Hardware Skill" in skill and "`0x10000000`" in skill

    dts = pick("dts").render(ctx)
    assert "interrupt-controller;" in dts
    assert "interrupt-parent = <&plic0>;" in dts
    assert "interrupts = <3>;" in dts
