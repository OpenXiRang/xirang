"""测试物理约束（sdc/xdc/lpf/pcf/upf/bsdl）、ld/bsp/datasheet、pinout --freeze 与 XR-PIN-002。"""
import pathlib
import tempfile
import yaml

from xirang.core.resolve import resolve
from xirang.ws import find
import xirang.out.export  # noqa: F401
from xirang.out.hw import pinout_freeze
from xirang.out.shoumu import render_bundle, render_datasheet, render_ld
from xirang.out.target import Ctx, pick


def test_constraints_bsp_datasheet_and_pinout_freeze():
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        ipd = root / "sram"
        ipd.mkdir()
        (ipd / "ip.yaml").write_text(yaml.safe_dump({
            "name": "sram", "version": "0.1.0", "spec": "0.3", "kind": "ip",
            "contract": {"ctrl": {"shape": "flat", "aw": 16, "dw": 32}},
            "clocks": [{"name": "clk", "mhz": 100.0}, {"name": "usb_clk", "mhz": 48.0}],
            "links": [{"from": "sys", "to": "usb", "cdc": True}],
            "emit": [{"kind": "bsv", "package": "Sram", "module": "mkSram",
                      "config_type": "SramCfg", "interface": "SramIfc",
                      "pins": [{"name": "io", "type": "Bit#(2)"}]}],
        }, sort_keys=False), encoding="utf-8")
        (ipd / "regmap.yaml").write_text(yaml.safe_dump({
            "ip": "sram", "contract": {"aw": 16, "dw": 32}, "base": "0x20000000", "size": "0x10000",
            "regs": [{"name": "cfg", "offset": "0x00", "fields": [{"name": "val", "width": 32, "sw": "rw", "hw": "r", "reset": 0}]}],
        }, sort_keys=False), encoding="utf-8")

        pkgs = find.index([root])
        res = resolve("sram", [root])
        ctx = Ctx(res=res, pkgs=pkgs)

        sdc = pick("sdc").render(ctx)
        assert "create_clock -name usb_clk" in sdc
        assert "set_clock_groups -asynchronous" in sdc
        assert "set_bus_skew" in sdc

        assert "PACKAGE_PIN" in pick("xdc").render(ctx)
        assert "LOCATE COMP" in pick("lpf").render(ctx)
        assert "set_io " in pick("pcf").render(ctx)
        assert "create_power_domain PD_TOP" in pick("upf").render(ctx)
        assert "BOUNDARY_LENGTH" in pick("bsdl").render(ctx)

        ld = render_ld(ctx)
        assert "_stack = ORIGIN(RAM) + LENGTH(RAM)" in ld
        assert "_heap_end = _stack;" in ld

        bsp_bytes = render_bundle(ctx)
        assert len(bsp_bytes) > 100

        ds = render_datasheet(ctx)
        assert "Technical Reference Manual" in ds
        assert "0x20000000" in ds

        po_file = root / "pinout.yaml"
        mapping = pinout_freeze(ctx, po_file)
        assert "clk" in mapping
        assert po_file.is_file()
