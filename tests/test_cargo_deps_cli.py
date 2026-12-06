"""Cargo 风格依赖（package/tag/workspace）、ran add/rm、以及 features type=int 测试。"""
import pathlib
import subprocess
import pytest
import yaml

from xirang.cli import main as cli_main
from xirang_core.lock import make_lock, resolve_deps, verify_lock
from xirang_core.manifest import Bad, Pkg
from xirang_core.resolve import resolve
from xirang_gen.wrap import wrap
from xirang_out import kconf
from xirang_out.export import to_kconfig
from xirang_ws import find


def _git(repo: pathlib.Path, *args: str) -> str:
    r = subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return r.stdout.strip()


def _init_git_pkg(root: pathlib.Path, name: str, ver: str = "0.2.0"):
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "ip.yaml").write_text(yaml.safe_dump({
        "name": name, "version": ver, "spec": "0.3", "kind": "ip",
        "contract": {"ctrl": {"aw": 8, "dw": 32}},
        "emit": [{"kind": "bsv", "package": name.title(), "module": f"mk{name.title()}"}],
    }, sort_keys=False), encoding="utf-8")
    _git(d, "init", "-q")
    _git(d, "config", "user.name", "Test")
    _git(d, "config", "user.email", "test@example.com")
    _git(d, "add", ".")
    _git(d, "commit", "-q", "-m", "init")
    _git(d, "tag", f"v{ver}")
    return d


def test_cargo_package_alias_tag_workspace_and_add_rm(tmp_path: pathlib.Path):
    _init_git_pkg(tmp_path, "gpio", "0.2.0")
    _init_git_pkg(tmp_path, "spi", "0.3.0")

    (tmp_path / "workspace.yaml").write_text(yaml.safe_dump({
        "xirang-workspace": 1,
        "members": ["*"],
        "deps": {
            "spi": {"git": "https://example.com/spi.git", "tag": "v0.3.0", "version": "^0.3"},
        },
    }, sort_keys=False), encoding="utf-8")

    top_dir = tmp_path / "soc"
    top_dir.mkdir()
    (top_dir / "ip.yaml").write_text(yaml.safe_dump({
        "name": "soc", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "bus": "apb4",
        "deps": {
            "my_gpio": {"package": "gpio", "version": "^0.2", "path": "../gpio"},
            "spi": {"workspace": True},
        },
        "instances": [{"name": "g0", "of": "gpio"}],
    }, sort_keys=False), encoding="utf-8")

    _, ws, idx = find.open_([tmp_path])
    srcs = {}
    resolved = resolve_deps(Pkg(top_dir), idx, srcs, ws_deps=ws.effective_deps())
    assert set(resolved) == {"soc", "gpio", "spi"}
    lock = make_lock(Pkg(top_dir), resolved, tmp_path, srcs)
    assert verify_lock(lock, resolved) == []

    # Missing workspace dep -> XR-DEP-005
    bad_dir = tmp_path / "bad_soc"
    bad_dir.mkdir()
    (bad_dir / "ip.yaml").write_text(yaml.safe_dump({
        "name": "bad_soc", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "deps": {"uart": {"workspace": True}},
    }, sort_keys=False), encoding="utf-8")
    with pytest.raises(Bad, match="XR-DEP-005"):
        resolve_deps(Pkg(bad_dir), idx, ws_deps=ws.effective_deps())

    # ran add & ran rm CLI roundtrip
    assert cli_main(["-p", str(tmp_path), "add", "soc", "my_uart",
                     "--package", "uart", "--version", "^0.1", "--workspace"]) == 0
    doc = yaml.safe_load((top_dir / "ip.yaml").read_text(encoding="utf-8"))
    assert doc["deps"]["my_uart"] == {"workspace": True, "package": "uart", "version": "^0.1"}
    assert cli_main(["-p", str(tmp_path), "rm", "soc", "my_uart"]) == 0
    doc2 = yaml.safe_load((top_dir / "ip.yaml").read_text(encoding="utf-8"))
    assert "my_uart" not in doc2["deps"]


def test_features_int_validation_kconfig_and_wrap(tmp_path: pathlib.Path):
    d = tmp_path / "gpio"
    d.mkdir()
    (d / "ip.yaml").write_text(yaml.safe_dump({
        "name": "gpio", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "params": {"numPins": {"type": "int", "default": 16, "range": [1, 32]}},
        "features": {
            "outMask": {"type": "int", "default": 255, "range": [0, 65535]},
            "adc": {"type": "bool", "default": False},
        },
        "contract": {"ctrl": {"aw": 8, "dw": 32}},
        "emit": [
            {"kind": "bsv", "package": "Gpio", "module": "mkGpio",
             "interface": "GpioIfc", "config_type": "GpioCfg"},
            {"kind": "verilog-flat", "bus": "apb4"},
        ],
    }, sort_keys=False), encoding="utf-8")

    res = resolve("gpio", [tmp_path], cli={"outMask": 0xF3, "adc": True})
    vals = res.instances[0].values
    assert vals["outMask"].value == 0xF3
    bsv = wrap(Pkg(d), vals)
    assert "outMask: 243" in bsv
    assert "adc: True" in bsv

    # Kconfig export + .config roundtrip for int feature
    kc = to_kconfig(res, {"gpio": Pkg(d)})
    assert "OUTMASK" in kc
    dotcfg = tmp_path / ".config"
    dotcfg.write_text("CONFIG_GPIO_OUTMASK=127\nCONFIG_GPIO_ADC=y\n", encoding="utf-8")
    res2 = resolve("gpio", [tmp_path])
    kconf.read(dotcfg, res2, {"gpio": Pkg(d)})
    assert res2.instances[0].values["outMask"].value == 127
    assert res2.instances[0].values["adc"].value is True

    # Out of range default in features: -> Bad
    bad = tmp_path / "bad_ip"
    bad.mkdir()
    (bad / "ip.yaml").write_text(yaml.safe_dump({
        "name": "bad_ip", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "features": {"mask": {"type": "int", "default": 999, "range": [0, 15]}},
    }, sort_keys=False), encoding="utf-8")
    with pytest.raises(Bad, match="超出 range"):
        Pkg(bad)
