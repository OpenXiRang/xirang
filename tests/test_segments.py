import pathlib
import pytest
import yaml

from xirang_core.manifest import Bad, Pkg
from xirang_core.resolve import resolve
from xirang_gen.segments import validate_segments


def _make_soc(tmp_path: pathlib.Path, segments: dict, links: list) -> tuple[Pkg, dict]:
    gdir = tmp_path / "gpio"
    (gdir / "hwsrc").mkdir(parents=True, exist_ok=True)
    (gdir / "ip.yaml").write_text(yaml.safe_dump({
        "name": "gpio", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "contract": {"version": 1, "ctrl": {"shape": "flat", "aw": 8, "dw": 32}},
        "emit": [{"kind": "bsv", "package": "Gpio", "module": "mkGpio",
                  "config_type": "GpioCfg", "interface": "GpioIfc", "ctrl": "regs"}],
    }), encoding="utf-8")
    (gdir / "regmap.yaml").write_text("base: 0x1000\nsize: 0x100\n", encoding="utf-8")

    sdir = tmp_path / "soc"
    (sdir / "hwsrc").mkdir(parents=True, exist_ok=True)
    (sdir / "ip.yaml").write_text(yaml.safe_dump({
        "name": "soc", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "bus": "apb4",
        "instances": [{"name": "g0", "of": "gpio", "addr": 0x1000}],
        "segments": segments,
        "links": links,
    }), encoding="utf-8")
    return Pkg(sdir), resolve("soc", [tmp_path])


def test_segments_valid_cdc_and_bridge(tmp_path: pathlib.Path):
    pkg, res = _make_soc(
        tmp_path,
        segments={
            "root": {"bus": "axi4-lite", "clock": "clk_sys", "aw": 32, "dw": 32},
            "periph": {"parent": "root", "bus": "apb4", "clock": "clk_io", "aw": 32, "dw": 32,
                       "instances": ["g0"]},
        },
        links=[{"from": "root", "to": "periph", "bridge": "axi2apb", "cdc": True}],
    )
    plan = validate_segments(pkg, res)
    assert "root" in plan.segments and "periph" in plan.segments
    assert plan.links[0]["cdc"] is True


def test_segments_cycle_rejected(tmp_path: pathlib.Path):
    pkg, res = _make_soc(
        tmp_path,
        segments={
            "a": {"parent": "b"},
            "b": {"parent": "a"},
        },
        links=[],
    )
    with pytest.raises(Bad, match="成环"):
        validate_segments(pkg, res)


def test_segments_protocol_width_cdc_diagnostics(tmp_path: pathlib.Path):
    pkg1, res1 = _make_soc(
        tmp_path,
        segments={"a": {"bus": "axi4-lite"}, "b": {"parent": "a", "bus": "apb4"}},
        links=[{"from": "a", "to": "b"}],
    )
    with pytest.raises(Bad, match="XR-CONV-001"):
        validate_segments(pkg1, res1)

    pkg2, res2 = _make_soc(
        tmp_path,
        segments={"a": {"dw": 64}, "b": {"parent": "a", "dw": 32}},
        links=[{"from": "a", "to": "b"}],
    )
    with pytest.raises(Bad, match="XR-CONV-002"):
        validate_segments(pkg2, res2)

    pkg3, res3 = _make_soc(
        tmp_path,
        segments={"a": {"clock": "clk_fast"}, "b": {"parent": "a", "clock": "clk_slow"}},
        links=[{"from": "a", "to": "b"}],
    )
    with pytest.raises(Bad, match="XR-CDC-001"):
        validate_segments(pkg3, res3)
