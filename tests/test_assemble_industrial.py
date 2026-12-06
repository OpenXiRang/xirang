"""测试装配工业特性：bus: neutral 递归子系统、exports.tie 驱动、pure-stream、segments/links、doc 往返。"""
import pathlib
import tempfile
import yaml

from xirang_core.resolve import resolve
from xirang_ws import find
from xirang_gen.assemble import assemble
from xirang_out.doc import from_doc, to_doc


def _write_leaf(d: pathlib.Path, name: str, base: str):
    d.mkdir(parents=True, exist_ok=True)
    (d / "ip.yaml").write_text(yaml.safe_dump({
        "name": name, "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "contract": {"ctrl": {"shape": "flat", "aw": 8, "dw": 32}},
        "emit": [{"kind": "bsv", "package": name.capitalize(), "module": f"mk{name.capitalize()}",
                  "config_type": f"{name.capitalize()}Cfg", "interface": f"{name.capitalize()}Ifc",
                  "pins": [{"name": "tx_in", "type": "Bit#(1)"}]}],
    }, sort_keys=False), encoding="utf-8")
    (d / "regmap.yaml").write_text(yaml.safe_dump({
        "ip": name, "contract": {"aw": 8, "dw": 32}, "base": base, "size": "0x100",
        "regs": [{"name": "ctrl", "offset": "0x00", "fields": [{"name": "val", "width": 32, "sw": "rw", "hw": "r", "reset": 0}]}],
    }, sort_keys=False), encoding="utf-8")


def test_neutral_subsystem_and_tie_and_doc_roundtrip():
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        _write_leaf(root / "u0", "u0", "0x10000000")
        sub = root / "subsys"
        sub.mkdir()
        (sub / "ip.yaml").write_text(yaml.safe_dump({
            "name": "subsys", "version": "0.1.0", "spec": "0.3", "kind": "ip",
            "bus": "neutral",
            "contract": {"ctrl": {"shape": "flat", "aw": 16, "dw": 32}},
            "deps": {"u0": {"path": "../u0"}},
            "instances": [{"name": "i0", "of": "u0", "addr": "0x1000", "space": "pcie", "bar": 0, "bdf": "00:01.0"}],
            "exports": {"tie": {"i0.tx_in": "1'b0"}, "pins": []},
        }, sort_keys=False), encoding="utf-8")
        pkgs = find.index([root])
        res = resolve("subsys", [root])
        bsv = assemble(res, pkgs, "Subsys")
        assert "interface RegIf#(16, 32) regs;" in bsv
        assert "interface regs = fab;" in bsv
        assert "rule tie_0;" in bsv
        assert "i0.tx_in(1'b0);" in bsv

        doc = to_doc(res)
        res2 = from_doc(doc, pkgs)
        assert res2.instances[0].space == "pcie"
        assert res2.instances[0].bar == 0
        assert res2.instances[0].bdf == "00:01.0"
