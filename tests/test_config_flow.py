import json
import pathlib
import sys

from xirang.cli import main
from xirang_core.resolve import resolve
from xirang_out import kconf
from xirang_out.export import to_kconfig
from xirang_ws import find, manifest as wsman


def _mk_pkg(root: pathlib.Path, name: str, ip: dict):
    import yaml
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "ip.yaml").write_text(yaml.safe_dump(ip, sort_keys=False), encoding="utf-8")
    return d


def test_fragments_and_config_roundtrip(tmp_path, capsys):
    _mk_pkg(tmp_path, "gpio", {
        "name": "gpio", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "contract": {"ctrl": {"shape": "flat", "aw": 8, "dw": 32}},
        "params": {"numPins": {"type": "int", "default": 16, "range": [1, 32]}},
        "features": {
            "irq": {"type": "bool", "default": True},
            "bidir": {"type": "bool", "default": False, "depends": ["irq"]},
        },
    })
    _mk_pkg(tmp_path, "top", {
        "name": "top", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "bus": "apb4",
        "instances": [{"name": "g0", "of": "gpio"}],
        "fragments": {"slim": {"g0.numPins": 4, "g0.irq": False}},
    })

    res = resolve("top", [tmp_path], fragments=["slim"])
    inst = res.instances[0]
    assert inst.values["numPins"].value == 4
    assert inst.values["numPins"].layer == "fragment"
    assert inst.values["numPins"].winner.origin == "fragment:slim"
    assert inst.values["irq"].value is False

    pkgs = find.load_all([tmp_path])
    sdef = kconf.savedefconfig(res, pkgs)
    assert sdef["instances"]["g0"] == {"numPins": 4, "irq": False}

    # olddefconfig from TOML (VX_config.toml)
    toml_file = tmp_path / "VX_config.toml"
    toml_file.write_text("[g0]\nnumPins = 8\nobsolete_knob = true\n", encoding="utf-8")
    res2 = resolve("top", [tmp_path])
    res2, added, dropped = kconf.olddefconfig(toml_file, res2, pkgs)
    assert res2.instances[0].values["numPins"].value == 8
    assert "g0.irq" in added
    assert "g0.obsolete_knob" in dropped

    # preset allyes / allno respecting depends
    kconf.apply_preset(res2, pkgs, "allyes")
    assert res2.instances[0].values["numPins"].value == 32
    assert res2.instances[0].values["bidir"].value is True
    kconf.apply_preset(res2, pkgs, "allno")
    assert res2.instances[0].values["numPins"].value == 1
    assert res2.instances[0].values["irq"].value is False
    assert res2.instances[0].values["bidir"].value is False

    # kconfig .config round-trip
    dotcfg = tmp_path / ".config"
    dotcfg.write_text("CONFIG_G0_NUMPINS=12\nCONFIG_G0_IRQ=y\n", encoding="utf-8")
    res3 = resolve("top", [tmp_path])
    kconf.read_any(dotcfg, res3, pkgs)
    assert res3.instances[0].values["numPins"].value == 12
    assert to_kconfig(res3, pkgs).startswith("#")

    # CLI --json + --fragment
    old_argv = sys.argv
    try:
        sys.argv = ["ran", "-p", str(tmp_path), "config", "top", "--fragment", "slim", "--json"]
        assert main() == 0
    finally:
        sys.argv = old_argv
    out = json.loads(capsys.readouterr().out)
    assert out["instances"][0]["knobs"]["numPins"]["value"] == 4
    assert out["instances"][0]["knobs"]["numPins"]["layer"] == "fragment"


def test_workspace_fragments(tmp_path):
    import yaml
    _mk_pkg(tmp_path, "uart", {
        "name": "uart", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "contract": {"ctrl": {"shape": "flat", "aw": 8, "dw": 32}},
        "params": {"fifo": {"type": "int", "default": 8, "range": [2, 64]}},
    })
    (tmp_path / "workspace.yaml").write_text(yaml.safe_dump({
        "xirang-workspace": 1,
        "members": ["*"],
        "fragments": {"deep_fifo": {"fifo": 32}},
    }, sort_keys=False), encoding="utf-8")
    ws = wsman.find([tmp_path])
    res = resolve("uart", [tmp_path], ws=ws, fragments=["deep_fifo"])
    assert res.instances[0].values["fifo"].value == 32
    assert res.instances[0].values["fifo"].winner.origin == "fragment:deep_fifo"
