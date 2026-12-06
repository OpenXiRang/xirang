"""Yocto Poky / QEMU 风格多层级递归工作区树测试。"""
import pathlib
import pytest
import yaml

from xirang.cli import main as cli_main
from xirang_core.manifest import Bad
from xirang_core.resolve import resolve
from xirang_ws import find, manifest as wsman


def _mk_ip(root: pathlib.Path, name: str, val: int = 8):
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "ip.yaml").write_text(yaml.safe_dump({
        "name": name, "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "params": {"width": {"type": "int", "default": val, "range": [1, 64]}},
        "contract": {"ctrl": {"aw": 8, "dw": 32}},
        "emit": [{"kind": "bsv", "package": name.title(), "module": f"mk{name.title()}"}],
    }, sort_keys=False), encoding="utf-8")


def test_recursive_three_level_tree_and_parent_override(tmp_path: pathlib.Path, capsys):
    # Level 3: plain Poky IP layer (no workspace.yaml)
    layer_l3 = tmp_path / "layer-periph"
    _mk_ip(layer_l3, "uart", 8)

    # Level 2: sub-workspace with its own workspace.yaml + layer
    ws_l2 = tmp_path / "ws-soc"
    ws_l2.mkdir()
    _mk_ip(ws_l2, "spi", 8)
    (ws_l2 / "workspace.yaml").write_text(yaml.safe_dump({
        "xirang-workspace": 1,
        "members": ["spi", "uart"],
        "workspaces": ["../layer-periph"],
        "defaults": {"uart.width": 16, "spi.width": 16},
        "deps": {"uart": {"path": "../layer-periph/uart"}},
        "env": {"PDK_CORNER": "TYP", "SHARED_VAR": "from_child"},
        "fragments": {"fast": {"uart.width": 32}},
    }, sort_keys=False), encoding="utf-8")

    # Level 1: top workspace overriding child defaults, deps, env
    ws_l1 = tmp_path / "ws-top"
    ws_l1.mkdir()
    _mk_ip(ws_l1, "gpio", 8)
    (ws_l1 / "workspace.yaml").write_text(yaml.safe_dump({
        "xirang-workspace": 1,
        "members": ["gpio"],
        "workspaces": ["../ws-soc"],
        "defaults": {"uart.width": 24},
        "env": {"SHARED_VAR": "from_parent"},
    }, sort_keys=False), encoding="utf-8")

    search, ws, idx = find.open_([ws_l1])
    assert ws is not None
    assert set(idx) == {"gpio", "spi", "uart"}
    assert ws.effective_env()["PDK_CORNER"] == "TYP"
    assert ws.effective_env()["SHARED_VAR"] == "from_parent"
    assert "uart" in ws.effective_deps()

    # Parent overrides child default (24 beats 16)
    res_uart = resolve("uart", list(dict.fromkeys([*search, *ws.all_roots()])), ws=ws)
    assert res_uart.instances[0].values["width"].value == 24
    # Child default applies when parent doesn't override
    res_spi = resolve("spi", list(dict.fromkeys([*search, *ws.all_roots()])), ws=ws)
    assert res_spi.instances[0].values["width"].value == 16

    # status --tree CLI
    rc = cli_main(["-p", str(ws_l1), "status", "--tree"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "ws-top (workspace:" in out
    assert "ws-soc (workspace:" in out
    assert "layer-periph (layer:" in out


def test_recursive_workspace_cycle_and_missing(tmp_path: pathlib.Path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir(); b.mkdir()
    (a / "workspace.yaml").write_text(yaml.safe_dump({
        "xirang-workspace": 1, "workspaces": ["../b"],
    }), encoding="utf-8")
    (b / "workspace.yaml").write_text(yaml.safe_dump({
        "xirang-workspace": 1, "workspaces": ["../a"],
    }), encoding="utf-8")

    with pytest.raises(Bad, match="XR-WS-001"):
        wsman.read(a)

    c = tmp_path / "c"
    c.mkdir()
    (c / "workspace.yaml").write_text(yaml.safe_dump({
        "xirang-workspace": 1, "workspaces": ["../does-not-exist"],
    }), encoding="utf-8")
    with pytest.raises(Bad, match="XR-WS-002"):
        wsman.read(c)
