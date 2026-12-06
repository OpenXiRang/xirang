"""测试供应链门禁（vendor/sync --offline/audit XR-LIC-001/MAT-001/SRC-005/DEP-006/reprotest/dse/schema/sarif）。"""
import json
import pathlib
import tempfile
import yaml

from xirang.cli import main as cli_main
from xirang_core.diag import format_diagnostics
from xirang_ws import find
from xirang_flow.cache import cache_get, cache_key, cache_put, mem_aware_workers
from xirang_ws.supply import audit_workspace, dse_search, reprotest, reverse_tree, sync_workspace_offline, vendor_workspace


def test_supply_audit_cache_and_cli(capsys):
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        ipd = root / "badip"
        ipd.mkdir()
        (ipd / "ip.yaml").write_text(yaml.safe_dump({
            "name": "badip", "version": "0.1.0", "spec": "0.3", "kind": "ip",
            "identity": {"license": "GPL-3.0", "maturity": "asic-ready"},
            "deps": {"amba": {"path": "../amba"}},
            "contract": {"ctrl": {"shape": "flat", "aw": 8, "dw": 32}},
            "params": {"n": {"type": "int", "default": 4, "range": [1, 8]}},
            "area": {"base": 100.0, "params": {"n": {"per": 10.0}}},
            "emit": [{"kind": "bsv", "package": "BadIp", "module": "mkBadIp",
                      "config_type": "BadCfg", "interface": "BadIfc"}],
        }, sort_keys=False), encoding="utf-8")
        (ipd / "regmap.yaml").write_bytes(
            b"ip: badip\r\ncontract: {aw: 8, dw: 32}\r\nbase: 0x10000000\r\nsize: 0x100\r\nregs: []\r\n"
        )
        pkgs = find.index([root])
        pkg = pkgs["badip"]

        findings = audit_workspace(pkgs, view="syn")
        codes = {f["code"] for f in findings}
        assert {"XR-LIC-001", "XR-MAT-001", "XR-DEP-006", "XR-SRC-005"}.issubset(codes)

        sarif = json.loads(format_diagnostics(findings, fmt="sarif"))
        assert sarif["version"] == "2.1.0"
        assert len(sarif["runs"][0]["results"]) >= 4

        vdir = root / "vendor"
        vendor_workspace(pkgs, vdir)
        ok, errs = sync_workspace_offline(vdir)
        assert ok and not errs

        ok_rep, _ = reprotest(pkg, pkgs)
        assert ok_rep

        best = dse_search(pkg, pkgs, max_um2=160.0)
        assert best is not None and best["area_um2"] <= 160.0

        assert reverse_tree("amba", pkgs) == ["badip"]

        # Cache & memory-aware worker check
        assert mem_aware_workers(4) >= 1
        ck = cache_key("abc", {"n": 4}, "sim", "t1")
        cache_put(root, ck, {"ok": True})
        assert cache_get(root, ck) == {"ok": True}

        # Schema CLI check
        sc_dir = root / "schemas"
        assert cli_main(["schema", "-o", str(sc_dir)]) == 0
        assert (sc_dir / "ip.schema.json").is_file()
