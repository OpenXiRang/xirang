import json
import pathlib

from xirang.gen import frame


def test_parse_def_geometry_and_spec_table(tmp_path: pathlib.Path) -> None:
    def_file = tmp_path / "chip.def"
    def_file.write_text(
        "VERSION 5.8 ;\nUNITS DISTANCE MICRONS 2000 ;\n"
        "DIEAREA ( 0 0 ) ( 2000000 1500000 ) ;\nEND DESIGN\n",
        encoding="utf-8",
    )
    doc = {
        "design": "demo-chip",
        "top": "demo_top",
        "frame": "mpc",
        "mhz": 50.0,
        "pads": {
            "width": 66,
            "used": 2,
            "bits": [
                {"bit": 0, "kind": "in", "in": "rx[0]", "out": None, "oe": None},
                {"bit": 1, "kind": "out", "in": None, "out": "tx[0]", "oe": None},
            ],
        },
        "ecc": {"ok": True, "area_um2": 1234.5},
    }
    spec = frame.spec_table(doc, def_file)
    assert spec["design"] == "demo-chip"
    assert spec["dbu"] == 2000
    assert spec["die_bbox_um"] == [0.0, 0.0, 1000.0, 750.0]
    assert spec["io_used_bits"] == 2
    assert spec["io_payload_width"] == 66
    assert spec["limits"]["max_io_bits"] == 73
    assert spec["measured"] == {"ok": True, "area_um2": 1234.5}


def test_spec_table_defaults_without_def() -> None:
    doc = {"design": "x", "top": "y", "frame": "mpc", "mhz": 50, "pads": {"width": 66, "used": 0, "bits": []}}
    spec = frame.spec_table(doc)
    assert spec["dbu"] == 1000
    assert spec["die_bbox_um"] is None
    assert spec["measured"] is None
    # Ensure JSON serializable
    json.dumps(spec)
