import pathlib
import subprocess
import yaml

from xirang_core import sources
from xirang_core.lock import make_lock, resolve_deps
from xirang_core.manifest import Pkg


def test_sv_order_topological(tmp_path: pathlib.Path):
    f_top = tmp_path / "top.sv"
    f_leaf = tmp_path / "leaf.sv"
    f_pkg = tmp_path / "types_pkg.sv"
    f_top.write_text("import types_pkg::*;\nmodule top; leaf u0(); endmodule\n", encoding="utf-8")
    f_leaf.write_text("import types_pkg::*;\nmodule leaf; endmodule\n", encoding="utf-8")
    f_pkg.write_text("package types_pkg; typedef logic [31:0] u32_t; endpackage\n", encoding="utf-8")

    ordered = sources.order_sv([f_top, f_leaf, f_pkg])
    assert [p.name for p in ordered] == ["types_pkg.sv", "leaf.sv", "top.sv"]


def test_three_key_deps_patch_and_rtl_order_in_lock(tmp_path: pathlib.Path):
    dep = tmp_path / "xs"
    (dep / "rtl").mkdir(parents=True)
    (dep / "rtl" / "a_top.sv").write_text("import b_pkg::*;\nmodule a_top; endmodule\n", encoding="utf-8")
    (dep / "rtl" / "b_pkg.sv").write_text("package b_pkg; endpackage\n", encoding="utf-8")
    (dep / "ip.yaml").write_text(yaml.safe_dump({
        "name": "xs", "version": "0.1.0", "spec": "0.3", "kind": "ip", "lang": "sv",
        "contract": {"version": 1, "ctrl": {"shape": "none"}},
        "emit": [{
            "kind": "foreign", "lang": "sv", "top": "a_top",
            "rtl": ["rtl/b_pkg.sv", "rtl/a_top.sv"],
            "clock": {"port": "clk"},
            "ports": [{"endpoint": "io", "kind": "physical", "prefix": "io_"}],
        }],
    }), encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "nanhu"], cwd=dep, check=True)
    subprocess.run(["git", "config", "user.name", "test"], cwd=dep, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=dep, check=True)
    subprocess.run(["git", "add", "."], cwd=dep, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init", "--no-gpg-sign"], cwd=dep, check=True)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=dep, text=True).strip()

    app = tmp_path / "app"
    (app / "hwsrc").mkdir(parents=True)
    (app / "ip.yaml").write_text(yaml.safe_dump({
        "name": "app", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "deps": {
            "xs": {"repo": "https://example.com/xs.git", "branch": "nanhu", "ref": sha},
        },
        "patch": {
            "xs": {"repo": "https://example.com/xs.git", "branch": "nanhu", "ref": sha},
        },
    }), encoding="utf-8")

    p_app = Pkg(app)
    p_dep = Pkg(dep)
    sources = {}
    resolved = resolve_deps(p_app, {"app": p_app, "xs": p_dep}, sources=sources)
    lock = make_lock(p_app, resolved, tmp_path, sources=sources)
    xs_entry = next(p for p in lock["packages"] if p["name"] == "xs")
    assert xs_entry["source"] == {
        "repo": "https://example.com/xs.git", "branch": "nanhu", "ref": sha,
    }
    assert xs_entry["rtl_order"] == ["rtl/b_pkg.sv", "rtl/a_top.sv"]
