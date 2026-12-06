"""测试完整 SystemRDL 2.0、IP-XACT IEEE 1685-2022/2014 与逆向导入闭环。"""
import pathlib
import tempfile
import xml.etree.ElementTree as ET
import yaml

from xirang_core.resolve import resolve
from xirang_ws import find
import xirang_out.export  # noqa: F401
from xirang_out.target import Ctx, pick


def _make_rich_ip(d: pathlib.Path):
    (d / "ip.yaml").write_text(yaml.safe_dump({
        "name": "richip",
        "version": "0.2.0",
        "spec": "0.3",
        "kind": "ip",
        "contract": {"ctrl": {"shape": "flat", "aw": 8, "dw": 32}},
        "features": {
            "mode": {"type": "choice", "values": ["native", "compat"], "default": "native"},
        },
        "emit": [{"kind": "bsv", "package": "RichIp", "module": "mkRichIp",
                  "config_type": "RichCfg", "interface": "RichIfc"}],
    }, sort_keys=False), encoding="utf-8")
    (d / "regmap.yaml").write_text(yaml.safe_dump({
        "ip": "richip",
        "contract": {"aw": 8, "dw": 32},
        "base": "0x10000000",
        "size": "0x100",
        "enums": {"mode_e": {"IDLE": 0, "RUN": 1}},
        "regs": [
            {
                "name": "ctrl", "offset": "0x00", "desc": "control",
                "fields": [
                    {"name": "mode", "bits": "1:0", "sw": "rw", "hw": "r", "reset": 0,
                     "encode": "mode_e", "legal": [{"min": 0, "max": 1}]},
                    {"name": "trig", "bits": "2:2", "sw": "rw", "hw": "r", "reset": 0,
                     "singlepulse": True},
                ],
            },
            {
                "name": "irq_set", "offset": "0x04", "desc": "software irq injection",
                "fields": [
                    {"name": "val", "width": 8, "sw": "rw", "hw": "rw", "reset": 0,
                     "onwrite": "woset", "stickybit": True},
                ],
            },
            {
                "name": "ch_cfg", "offset": "0x10", "array": {"count": 2, "stride": 4},
                "fields": [{"name": "val", "width": 32, "sw": "rw", "hw": "r", "reset": 0}],
            },
        ],
        "mems": [
            {"name": "fifo", "offset": "0x80", "depth": 16, "width": 32, "sw": "rw", "impl": "auto"},
        ],
    }, sort_keys=False), encoding="utf-8")
    (d / "hwsrc").mkdir(exist_ok=True)
    (d / "hwsrc" / "RichIp.bsv").write_text("package RichIp; endpackage\n", encoding="utf-8")


def test_rdl_and_ipxact_2022_2014_roundtrip():
    with tempfile.TemporaryDirectory() as td:
        d = pathlib.Path(td) / "richip"
        d.mkdir()
        _make_rich_ip(d)
        pkgs = find.index([pathlib.Path(td)])
        res = resolve("richip", [pathlib.Path(td)])
        ctx = Ctx(res=res, pkgs=pkgs)

        rdl_txt = pick("rdl").render(ctx)
        assert "enum mode_e" in rdl_txt
        assert "onwrite = woset;" in rdl_txt
        assert "stickybit = true;" in rdl_txt
        assert "singlepulse = true;" in rdl_txt
        assert "external mem" in rdl_txt
        assert "ch_cfg[2]" in rdl_txt

        # Compile with reference MIT systemrdl-compiler
        from systemrdl import RDLCompiler
        rdl_compile_f = pathlib.Path(td) / "verify.rdl"
        rdl_compile_f.write_text(rdl_txt, encoding="utf-8")
        rdlc = RDLCompiler()
        rdlc.compile_file(str(rdl_compile_f))
        root_node = rdlc.elaborate()
        assert root_node.top is not None

        xml22 = pick("ipxact").render(ctx)
        assert "1685-2022" in xml22
        assert "oneToSet" in xml22
        assert "writeValueConstraint" in xml22
        assert "enumeratedValues" in xml22
        assert "<ipxact:busInterfaces>" in xml22
        assert "<ipxact:fileSets>" in xml22
        ET.fromstring(xml22)

        xml14 = pick("ipxact-2014").render(ctx)
        assert "1685-2014" in xml14
        ET.fromstring(xml14)

        # Reverse import check
        from xirang_out.importers import import_ipxact, import_rdl
        rdl_f = pathlib.Path(td) / "out.rdl"
        rdl_f.write_text(rdl_txt, encoding="utf-8")
        imported_rdl = import_rdl(rdl_f)
        assert len(imported_rdl["regs"]) >= 2

        xml_f = pathlib.Path(td) / "out.xml"
        xml_f.write_text(xml22, encoding="utf-8")
        imported_xml = import_ipxact(xml_f)
        assert imported_xml["ip"]["name"] == "richip"
        assert len(imported_xml["regmap"]["regs"]) >= 2
