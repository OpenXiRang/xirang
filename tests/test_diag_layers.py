import pathlib

from xirang.cli import main
from xirang_core import diag
from xirang_core.manifest import Pkg
from xirang_ws import manifest as wsman


def _mk_leaf(ws: pathlib.Path, name: str, extra: str = "") -> pathlib.Path:
    d = ws / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "ip.yaml").write_text(
        f"name: {name}\nversion: 0.1.0\nspec: '0.3'\n"
        f"params:\n  w:\n    type: int\n    default: 8\n{extra}",
        encoding="utf-8",
    )
    return d


def test_four_layer_precedence(tmp_path: pathlib.Path):
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    (ws_dir / "workspace.yaml").write_text(
        "xirang-workspace: 1\nmembers: ['*']\ndiagnostics:\n  XR-AREA-006: warn\n",
        encoding="utf-8",
    )
    ws = wsman.read(ws_dir)
    asm_dir = _mk_leaf(ws_dir, "top_asm", "diagnostics:\n  XR-AREA-006: error\n")
    pkg_dir = _mk_leaf(ws_dir, "leaf_ip", "diagnostics:\n  XR-AREA-006: info\n")
    layers = diag.collect_layers(
        Pkg(pkg_dir),
        ws=ws,
        assembly=Pkg(asm_dir),
        link=("seg0->seg1", {"XR-AREA-006": "noshow"}),
    )
    lv, why = diag.resolve("XR-AREA-006", layers)
    assert lv is diag.Level.noshow
    assert "链接" in why


def test_workspace_diag_blocks_and_pkg_overrides(tmp_path: pathlib.Path, capsys):
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    (ws_dir / "workspace.yaml").write_text(
        "xirang-workspace: 1\nmembers: ['*']\ndiagnostics:\n  XR-AREA-006: error\n",
        encoding="utf-8",
    )
    _mk_leaf(ws_dir, "noprice_a")
    _mk_leaf(ws_dir, "noprice_b", "diagnostics:\n  XR-AREA-006: info\n")

    rc_why = main(["-p", str(ws_dir), "config", "noprice_a", "--why", "XR-AREA-006"])
    assert rc_why == 0
    txt = capsys.readouterr().out
    assert "工作区 workspace.yaml" in txt
    assert "error" in txt

    rc_a = main(["-p", str(ws_dir), "test", "noprice_a", "-o", str(tmp_path / "t_a")])
    assert rc_a == 1

    rc_b = main(["-p", str(ws_dir), "test", "noprice_b", "-o", str(tmp_path / "t_b")])
    assert rc_b == 0
