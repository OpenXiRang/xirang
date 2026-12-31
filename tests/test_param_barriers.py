"""Tests for Dual-Barrier parameter validation (XR-PARAM-001 / XR-PARAM-002) and JSON Schema 2020-12."""
from __future__ import annotations

import pathlib

import pytest
import yaml

from xirang.lsp import diagnose_manifest
from xirang.core.constraints import check_constraints, eval_safe_expr, parse_safe_expr
from xirang.core.errors import Bad
from xirang.core.manifest import Pkg
from xirang.core.resolve import resolve_pkg
from xirang.core.schema import export_pkg_config_schema
from xirang.gen.check import param_rtl_parity


def _mk_core_pkg(tmp: pathlib.Path, extra_yaml: dict | None = None) -> Pkg:
    d = tmp / "mycore"
    (d / "hwsrc").mkdir(parents=True)
    (d / "rtl").mkdir(parents=True)
    (d / "rtl/core.sv").write_text(
        """module MyCore #(
  parameter int XLEN = 64,
  parameter int WAYS = 4
)(
  input  logic clk,
  input  logic rst_n,
  output logic irq_ack
);
  assign irq_ack = clk & rst_n;
endmodule
""",
        encoding="utf-8",
    )
    ip = {
        "name": "mycore",
        "version": "0.1.0",
        "spec": "2.0",
        "layer": "L4",
        "params": {
            "xlen": {"type": "choice", "values": [32, 64], "default": 64},
            "ways": {"type": "int", "range": [1, 16], "default": 4},
            "mshrs": {"type": "int", "range": [1, 8], "default": 2},
        },
        "features": {
            "ext_f": {"default": True},
            "zfinx": {"default": False},
            "sv39": {"default": True},
        },
        "guards": [
            {"when": {"xlen": 32}, "narrow": {"sv39": [False]}, "why": "Sv39 requires XLEN=64"},
        ],
        "constraints": [
            {"expr": "is_pow2(ways) and ways >= mshrs", "msg": "ways must be pow2 and >= mshrs"},
            {"when": {"zfinx": True}, "then": {"ext_f": False}, "msg": "Zfinx conflicts with F"},
        ],
        "emit": [
            {
                "kind": "foreign",
                "lang": "sv",
                "top": "MyCore",
                "rtl": ["rtl/core.sv"],
                "clock": {"port": "clk"},
                "reset": {"port": "rst_n", "active": "low"},
                "params": {"XLEN": "xlen", "WAYS": "ways"},
                "ports": [
                    {"endpoint": "irq_ack", "kind": "physical", "map": {"irq_ack": "irq_ack"}},
                ],
            }
        ],
    }
    if extra_yaml:
        ip.update(extra_yaml)
    (d / "ip.yaml").write_text(yaml.safe_dump(ip, sort_keys=False), encoding="utf-8")
    return Pkg(d)


def test_safe_expr_whitelist_and_reject():
    tree, names = parse_safe_expr("is_pow2(ways) and log2(ways) >= 1 and ways >= mshrs")
    assert names == {"ways", "mshrs"}
    assert eval_safe_expr(tree, {"ways": 4, "mshrs": 2}) is True
    assert eval_safe_expr(tree, {"ways": 3, "mshrs": 2}) is False
    for bad in ("__import__('os').system('id')", "a.b == 1", "foo(1)", "1 if True else 2"):
        with pytest.raises(Bad, match="XR-PARAM-001"):
            parse_safe_expr(bad)


def test_pkg_config_schema_2020_12(tmp_path: pathlib.Path):
    pkg = _mk_core_pkg(tmp_path)
    sc = export_pkg_config_schema(pkg)
    assert sc["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert sc["properties"]["xlen"]["enum"] == [32, 64]
    assert sc["properties"]["ways"]["minimum"] == 1
    assert sc["properties"]["ways"]["maximum"] == 16
    assert len(sc["allOf"]) >= 2
    assert sc["x-xirang-expr-constraints"][0]["expr"] == "is_pow2(ways) and ways >= mshrs"


def test_resolve_enforces_xr_param_001(tmp_path: pathlib.Path):
    pkg = _mk_core_pkg(tmp_path)
    ok = resolve_pkg(pkg, {"ways": 4, "mshrs": 4, "zfinx": False, "ext_f": True}, "test")
    assert ok["ways"].value == 4
    with pytest.raises(Bad, match="XR-PARAM-001.*pow2"):
        resolve_pkg(pkg, {"ways": 3, "mshrs": 2}, "test")
    with pytest.raises(Bad, match="XR-PARAM-001.*Zfinx"):
        resolve_pkg(pkg, {"zfinx": True, "ext_f": True}, "test")


def test_param_rtl_parity_mutation_red_green(tmp_path: pathlib.Path):
    pkg = _mk_core_pkg(tmp_path)
    assert param_rtl_parity(pkg) == []

    # Mutate RTL: remove parameter WAYS and flip irq_ack direction -> RED
    rtl = pkg.root / "rtl/core.sv"
    orig = rtl.read_text(encoding="utf-8")
    rtl.write_text(
        orig.replace("parameter int WAYS = 4", "parameter int GHOST = 4").replace("output logic irq_ack", "output logic irq_missing"),
        encoding="utf-8",
    )
    errs = param_rtl_parity(pkg)
    assert any("XR-PARAM-002" in e and "WAYS" in e for e in errs)
    assert any("XR-PARAM-002" in e and "irq_ack" in e for e in errs)

    # Restore -> GREEN
    rtl.write_text(orig, encoding="utf-8")
    assert param_rtl_parity(pkg) == []


def test_lsp_reports_bad_constraint():
    bad_yaml = """name: demo
version: 0.1.0
spec: "2.0"
layer: L4
params:
  ways:
    type: int
    default: 4
constraints:
  - expr: "__import__('os')"
"""
    diags = diagnose_manifest("file:///demo/ip.yaml", bad_yaml)
    assert any(d["code"] == "XR-PARAM-001" for d in diags)
    check_constraints([], {})


def test_tui_dual_barrier_controls():
    from xirang.tui import BudgetViewModel, TargetBudget

    vm = BudgetViewModel(
        "flagship",
        [TargetBudget("sky130", "mm2", 1.2, 8.0, 120.0, 48, 72)],
        param_schema=[
            {"name": "xlen", "type": "choice", "values": [32, 64], "default": 64},
            {"name": "ways", "type": "int", "range": [1, 16], "default": 4},
        ],
        guards=[{"when": {"xlen": 32}, "narrow": {"sv39": [False]}}],
        constraints=[{"pow2": "ways", "msg": "ways must be pow2"}],
    )
    out = vm.export_html()
    assert 'type="number" data-param="ways"' in out
    assert 'min="1" max="16"' in out
    assert 'data-param="xlen"' in out
    assert 'XR-PARAM-001: OK' in out
    assert 'opt.disabled = true' in out
    ansi = vm.render_ansi()
    assert "Dual-Barrier: 2 params, 1 guards, 1 constraints" in ansi
