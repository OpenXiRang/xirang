"""Tests for test.upstream default_only gating in manifest and matrix."""
import pathlib

import pytest

from xirang.core.manifest import Bad, Pkg
from xirang.flow import matrix


def _write_pkg(root: pathlib.Path, upstream_block: str) -> None:
    (root / "ip.yaml").write_text(f"""name: demo
version: 0.1.0
spec: '2.0'
kind: ip
layer: L4
lang: verilog
identity:
  slug: demo-openxirang
  display_name: Demo
  summary: Demo IP
  category: misc
  maturity: simulated
contract:
  version: 1
  ctrl:
    shape: none
    aw: 32
    dw: 32
params:
  w:
    type: choice
    values: [32, 64]
    default: 32
emit:
- kind: foreign
  lang: verilog
  top: demo_top
  rtl:
  - demo.v
  ports: []
  clock:
    port: clk
  reset:
    port: rst
    active: high
    sync: true
tasks:
  smoke: python3 -c "print('OK')"
{upstream_block}""", encoding="utf-8")
    (root / "demo.v").write_text("module demo_top(input clk, input rst); endmodule\n", encoding="utf-8")


def test_upstream_default_only_validation(tmp_path: pathlib.Path):
    _write_pkg(tmp_path, """test:
  upstream:
  - name: smoke
    task: smoke
    default_only: true
""")
    pkg = Pkg(tmp_path)
    assert pkg.upstream_tests()[0]["default_only"] is True

    _write_pkg(tmp_path, """test:
  upstream:
  - name: smoke
    task: smoke
    default_only: "yes"
""")
    with pytest.raises(Bad, match="default_only"):
        Pkg(tmp_path)


def test_matrix_skips_non_default_when_default_only(tmp_path: pathlib.Path, monkeypatch):
    _write_pkg(tmp_path, """test:
  upstream:
  - name: smoke
    task: smoke
    default_only: true
""")
    pkg = Pkg(tmp_path)
    ran_labels: list[str] = []

    monkeypatch.setattr(matrix.foreign, "elaborates", lambda p, v: [])

    def fake_run(p, task, vals, out_dir, secs=None, pkgs=None):
        ran_labels.append(out_dir.name)
        return ""

    monkeypatch.setattr(matrix.tasks, "run", fake_run)
    rep = matrix.run(pkg, {}, out=tmp_path / "out", self_tb=False, hooks_enabled=False)
    assert rep.failed == 0
    assert ran_labels == ["smokeDefault"]
    notes_by_lbl = {r.label: r.note for r in rep.rows}
    assert "仅在默认配置运行" in notes_by_lbl["W64"]
