"""XR-PKG-001、XR-DRV-001、清单动态 Target 发现、三态防空过与跨仓 DAG 审计测试。"""
import pathlib
import yaml

from xirang.cli import main as cli_main
from xirang.core import ext
from xirang.core.manifest import Pkg
from xirang.core.resolve import resolve
from xirang.flow.gate import preflight_solve
from xirang.gen.check import check_bsv_shadowing, check_driver_maturity
from xirang.ws.find import load_org_index
from xirang.ws.supply import audit_org_dag


def _w(root: pathlib.Path, doc: dict, files: dict[str, str] | None = None) -> pathlib.Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "ip.yaml").write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    for rel, content in (files or {}).items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
    return root


def test_xr_pkg_001_shadowing_positive_and_negative(tmp_path: pathlib.Path):
    xrabi = Pkg(_w(
        tmp_path / "xrabi",
        {"name": "xrabi", "version": "0.1.0", "spec": "2.0", "kind": "library", "layer": "L1"},
        {"hwsrc/RegIf.bsv": "package RegIf; endpackage\n"},
    ))
    hwcore = Pkg(_w(
        tmp_path / "hwcore",
        {"name": "hwcore", "version": "0.1.0", "spec": "0.3", "kind": "library"},
        {"hwsrc/RegIf.bsv": "package RegIf; endpackage\n"},
    ))
    leaf = Pkg(_w(
        tmp_path / "uart",
        {"name": "uart", "version": "0.1.0", "spec": "2.0", "kind": "ip", "layer": "L4", "deps": {"xrabi": "^0.1"}},
        {"hwsrc/Uart.bsv": "package Uart; endpackage\n"},
    ))
    assert check_bsv_shadowing(leaf, {"xrabi": xrabi}) == []
    errs = check_bsv_shadowing(leaf, {"xrabi": xrabi, "hwcore": hwcore})
    assert len(errs) == 1 and "XR-PKG-001" in errs[0] and "RegIf" in errs[0]


def test_xr_drv_001_planned_driver_rejected(tmp_path: pathlib.Path, monkeypatch):
    from xirang.core import ext

    monkeypatch.setitem(ext.REGISTRY.drivers, "circt", ext.DriverSpec(name="circt", maturity="planned"))
    planned = Pkg(_w(
        tmp_path / "demo_pl",
        {"name": "demo_pl", "version": "0.1.0", "spec": "2.0", "kind": "ip", "lang": "circt"},
        {"hwsrc/top.mlir": "// placeholder\n"},
    ))
    native = Pkg(_w(
        tmp_path / "demo_bsv",
        {"name": "demo_bsv", "version": "0.1.0", "spec": "2.0", "kind": "ip", "lang": ["bsv", "bh", "amaranth"]},
        {"hwsrc/Top.bsv": "package Top; endpackage\n"},
    ))
    errs = check_driver_maturity(planned)
    assert len(errs) == 1 and "XR-DRV-001" in errs[0] and "circt" in errs[0]
    assert check_driver_maturity(native) == []


def test_manifest_target_discovery_and_anti_vacuous_solve(tmp_path: pathlib.Path):
    reg = ext.Registry()
    assert reg.targets == {}

    _w(
        tmp_path / "custompdk",
        {
            "name": "custompdk",
            "version": "0.1.0",
            "spec": "2.0",
            "kind": "target",
            "layer": "X-Target",
            "provides": ["tech.sram"],
            "price": {"metrics": ["um2"]},
        },
    )
    _w(
        tmp_path / "leaf_ip",
        {
            "name": "leaf_ip",
            "version": "0.1.0",
            "spec": "2.0",
            "kind": "ip",
            "layer": "L4",
            "requires": ["tech.sram"],
        },
    )
    _w(
        tmp_path / "soc_top",
        {
            "name": "soc_top",
            "version": "0.1.0",
            "spec": "2.0",
            "kind": "ip",
            "layer": "L6",
            "target": "custompdk",
            "instances": [{"name": "u0", "of": "leaf_ip", "addr": 0}],
        },
    )
    pkgs = {p.name: Pkg(p) for p in tmp_path.iterdir()}
    assert reg.discover_targets(pkgs) == 1
    assert "custompdk" in reg.targets

    res = resolve("soc_top", [tmp_path])
    snap = preflight_solve(res, pkgs, target="custompdk")
    assert snap.ok
    assert snap.checks["capabilities"] == "PASS"
    assert snap.checks["sched"] == "NOT_DECLARED"
    assert snap.checks["noc"] == "NOT_DECLARED"
    assert snap.checks["segments"] == "NOT_DECLARED"


def test_audit_org_dag_and_index_loader(tmp_path: pathlib.Path):
    _w(tmp_path / "xrabi", {"name": "xrabi", "version": "0.1.0", "spec": "2.0", "kind": "library", "layer": "L1"})
    _w(
        tmp_path / "pdk_x",
        {
            "name": "pdk_x", "version": "0.1.0", "spec": "2.0", "kind": "target", "layer": "X-Target",
            "provides": ["tech.sram"], "deps": {"xrabi": "^0.1"},
        },
    )
    _w(
        tmp_path / "leaf_ok",
        {
            "name": "leaf_ok", "version": "0.1.0", "spec": "2.0", "kind": "ip", "layer": "L4",
            "deps": {"xrabi": "^0.1"},
        },
    )
    clean_pkgs = {p.name: Pkg(p) for p in tmp_path.iterdir()}
    assert audit_org_dag(clean_pkgs) == []
    assert cli_main(["-p", str(tmp_path), "audit", "--org"]) == 0

    _w(
        tmp_path / "bad_rev",
        {
            "name": "bad_rev", "version": "0.1.0", "spec": "2.0", "kind": "library", "layer": "L2",
            "deps": {"leaf_ok": "^0.1"},
        },
    )
    bad_pkgs = {p.name: Pkg(p) for p in tmp_path.iterdir()}
    errs = audit_org_dag(bad_pkgs)
    assert any(e["code"] == "XR-WS-001" for e in errs)
    assert cli_main(["-p", str(tmp_path), "audit", "--org"]) == 1

    idx_file = tmp_path / "packages.yaml"
    idx_file.write_text("index: 1\npackages:\n  cache:\n    repo: ipcoh\n    subdir: packages/cache\n", encoding="utf-8")
    loaded = load_org_index(idx_file)
    assert loaded["cache"]["repo"] == "ipcoh"


def test_audit_org_allows_unchecked_out_foreign_submodules(tmp_path):
    """audit --org 在未拉取上游黑盒子模块时仍能校验组织 DAG，而普通打开继续拦缺文件。"""
    import pytest
    from xirang.cli import main as cli_main
    from xirang.core.manifest import Bad, Pkg

    core = tmp_path / "fcore"
    core.mkdir()
    (core / "ip.yaml").write_text(
        """name: fcore
version: 0.1.0
spec: '2.0'
kind: ip
layer: L4
lang: verilog
socket:
  kind: core
  tier: M
emit:
- kind: foreign
  lang: verilog
  top: fcore_top
  rtl:
  - third_party/upstream/fcore_top.v
  ports:
  - endpoint: irq
    kind: event
    role: sink
    map:
      ext: irq_i
""",
        encoding="utf-8",
    )
    with pytest.raises(Bad):
        Pkg(core)
    assert cli_main(["-p", str(tmp_path), "audit", "--org"]) == 0


def test_update_lock_writes_valid_lockfile(tmp_path):
    """xirang update 应正确生成并刷新 xirang.lock（回归修复 write_lock 参数错位）。"""
    from xirang.cli import main as cli_main

    lib = tmp_path / "xrabi"
    lib.mkdir()
    (lib / "ip.yaml").write_text("name: xrabi\nversion: 0.1.0\nspec: '2.0'\nkind: library\nlayer: L1\n", encoding="utf-8")
    app = tmp_path / "demo"
    app.mkdir()
    (app / "ip.yaml").write_text("name: demo\nversion: 0.1.0\nspec: '2.0'\nkind: ip\nlayer: L4\ndeps:\n  xrabi: ^0.1\n", encoding="utf-8")
    assert cli_main(["-p", str(tmp_path), "update", "demo"]) == 0
    assert (app / "xirang.lock").is_file()
