"""Verify Xilinx 7-Series BGA XDC export, declarative board profiles, and multi-board tui."""
from __future__ import annotations

import pathlib
import tempfile
import yaml

from xirang.core import VERSION
from xirang.core.resolve import resolve
import xirang.out.export  # noqa: F401
from xirang.out.target import Ctx, pick
from xirang.ws import find


def _make_demo_pkg(root: pathlib.Path, board_file: pathlib.Path) -> Ctx:
    ipd = root / "demo_uart"
    ipd.mkdir()
    (ipd / "ip.yaml").write_text(
        yaml.safe_dump(
            {
                "name": "demo_uart",
                "version": "0.1.0",
                "spec": "2.0",
                "kind": "ip",
                "contract": {"ctrl": {"shape": "flat", "aw": 12, "dw": 32}},
                "pinout": {"from": str(board_file)},
                "emit": [
                    {
                        "kind": "bsv",
                        "package": "DemoUart",
                        "module": "mkDemoUart",
                        "config_type": "DemoUartCfg",
                        "interface": "DemoUartIfc",
                        "pins": [
                            {"name": "uart_tx", "type": "Bit#(1)"},
                            {"name": "uart_rx", "type": "Bit#(1)"},
                        ],
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    pkgs = find.index([root])
    res = resolve("demo_uart", [root])
    return Ctx(res=res, pkgs=pkgs)


def test_version_constant_and_ax7203_bga_xdc():
    assert VERSION == "0.7.7"
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        board = root / "alinx_ax7203.yaml"
        board.write_text(
            yaml.safe_dump(
                {
                    "board": "alinx-ax7203",
                    "part": "xc7a200tfbg484-2",
                    "default_iostandard": "LVCMOS33",
                    "bitstream": {"cfgbvs": "VCCO", "config_voltage": 3.3, "compress": True},
                    "clocks": [
                        {"name": "sys_clk", "port": "sys_clk_p", "mhz": 200.0, "iostandard": "DIFF_SSTL15"}
                    ],
                    "pins": {
                        "sys_clk_p": {"pin": "R4", "iostandard": "DIFF_SSTL15", "direction": "input"},
                        "sys_clk_n": {"pin": "T4", "iostandard": "DIFF_SSTL15", "direction": "input"},
                        "rst_n": {"pin": "T6", "iostandard": "LVCMOS15", "direction": "input"},
                        "uart_tx": {"pin": "P15", "iostandard": "LVCMOS33", "direction": "output"},
                        "uart_rx": {"pin": "R16", "iostandard": "LVCMOS33", "direction": "input"},
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        ctx = _make_demo_pkg(root, board)
        xdc = pick("xdc").render(ctx)
        assert "Target part: xc7a200tfbg484-2" in xdc
        assert "PACKAGE_PIN R4 [get_ports {sys_clk_p}]" in xdc
        assert "PACKAGE_PIN PR4" not in xdc
        assert "PACKAGE_PIN T4 [get_ports {sys_clk_n}]" in xdc
        assert "IOSTANDARD DIFF_SSTL15 [get_ports {sys_clk_p}]" in xdc
        assert "PACKAGE_PIN T6 [get_ports {rst_n}]" in xdc
        assert "IOSTANDARD LVCMOS15 [get_ports {rst_n}]" in xdc
        assert "PACKAGE_PIN P15 [get_ports {uart_tx}]" in xdc
        assert "create_clock -period 5.000 -name sys_clk [get_ports {sys_clk_p}]" in xdc
        assert "set_property CFGBVS VCCO [current_design]" in xdc
        assert "set_property CONFIG_VOLTAGE 3.3 [current_design]" in xdc
        assert "set_property BITSTREAM.GENERAL.COMPRESS TRUE [current_design]" in xdc
        assert "[get_ports {VDD}]" not in xdc


def test_pi_zn020_bga_xdc_and_pullup():
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        board = root / "alinx_pi_zn020.yaml"
        board.write_text(
            yaml.safe_dump(
                {
                    "board": "alinx-pi-zn020",
                    "part": "xc7z020clg400-1",
                    "default_iostandard": "LVCMOS33",
                    "bitstream": {"cfgbvs": "VCCO", "config_voltage": 3.3, "compress": True},
                    "clocks": [{"name": "clk", "port": "clk", "mhz": 50.0, "iostandard": "LVCMOS33"}],
                    "pins": {
                        "clk": {"pin": "U18", "iostandard": "LVCMOS33", "direction": "input"},
                        "rst_n": {"pin": "U19", "iostandard": "LVCMOS33", "direction": "input", "pullup": True},
                        "uart_tx": {"pin": "R14", "iostandard": "LVCMOS33", "direction": "output"},
                        "uart_rx": {"pin": "P14", "iostandard": "LVCMOS33", "direction": "input"},
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        ctx = _make_demo_pkg(root, board)
        xdc = pick("xdc").render(ctx)
        assert "PACKAGE_PIN U18 [get_ports {clk}]" in xdc
        assert "PACKAGE_PIN PU18" not in xdc
        assert "set_property PULLUP TRUE [get_ports {rst_n}]" in xdc
        assert "create_clock -period 20.000 -name clk [get_ports {clk}]" in xdc
