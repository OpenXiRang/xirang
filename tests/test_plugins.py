import pathlib
import pytest

from xirang.cli import main
from xirang_core import ext
from xirang_core.manifest import Bad, Pkg
from xirang_core.model import Candidate, Instance, Resolved, Value
from xirang_out.target import Target


def _ip(root: pathlib.Path, name: str, extra: str = "") -> pathlib.Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "ip.yaml").write_text(
        f"name: {name}\nversion: 0.1.0\nspec: '0.3'\n"
        f"params:\n  w:\n    type: int\n    default: 8\n{extra}",
        encoding="utf-8",
    )
    return d


def test_registry_duplicate_and_override():
    reg = ext.Registry()
    t1 = Target(name="fmt1", ext=".txt", desc="d1", render=lambda c: "1")
    t2 = Target(name="fmt1", ext=".txt", desc="d2", render=lambda c: "2")
    reg.register_exporter(t1)
    with pytest.raises(Bad, match="XR-PLUG-002"):
        reg.register_exporter(t2)
    reg.register_exporter(t2, override=True)
    assert reg.exporters["fmt1"].desc == "d2"


def test_registry_hook_unknown_event():
    reg = ext.Registry()
    with pytest.raises(Bad, match="XR-PLUG-003"):
        reg.register_hook(ext.HookSpec(event="before_deploy", name="bad", fn=lambda c: None))


def test_manifest_hook_invalid_event_and_missing_task(tmp_path: pathlib.Path):
    d1 = _ip(tmp_path, "p1", "hooks:\n  nope: [t1]\n")
    with pytest.raises(Bad, match="XR-PLUG-003"):
        Pkg(d1)
    d2 = _ip(tmp_path, "p2", "hooks:\n  before_build:\n    - { task: missing }\n")
    with pytest.raises(Bad, match="XR-PLUG-003"):
        Pkg(d2)


def test_hook_mutation_raises_xr_plug_004():
    reg = ext.Registry()
    v = Value(name="w", value=8, winner=Candidate("ip-default", 8, "ip.yaml"))
    res = Resolved(top="demo", bus="apb4", instances=[Instance(name="demo", of="demo", values={"w": v})])

    def mutate(ctx: ext.HookCtx):
        ctx.res.instances[0].values["w"].value = 16

    reg.register_hook(ext.HookSpec(event="before_export", name="mut", fn=mutate))
    with pytest.raises(Bad, match="XR-PLUG-004"):
        reg.emit("before_export", ext.HookCtx(event="before_export", res=res))


def test_cli_plugin_exporter_hook_and_doctor(tmp_path: pathlib.Path, capsys):
    ws = tmp_path / "ws"
    ws.mkdir()
    marker = tmp_path / "hook_ran.txt"
    plugin_file = tmp_path / "my_plugin.py"
    plugin_file.write_text(
        "from xirang_core import ext\n"
        "from xirang_out.target import Target\n"
        "PLUGIN_NAME = 'demo-plugin'\n"
        "def register(reg):\n"
        "    reg.register_exporter(Target('custom-txt', '.ctxt', 'custom', "
        "lambda ctx: f'TOP={ctx.res.top}\\n'), override=True)\n"
        "    reg.register_hook(ext.HookSpec(event='before_export', name='mark', "
        f"fn=lambda ctx: open({str(marker)!r}, 'w').write('ok')), override=True)\n",
        encoding="utf-8",
    )
    _ip(ws, "demo", f"plugins:\n  - {plugin_file}\n")

    out_f = tmp_path / "out.ctxt"
    rc = main(["-p", str(ws), "export", "demo", "-f", "custom-txt", "-o", str(out_f)])
    assert rc == 0
    assert out_f.read_text(encoding="utf-8") == "TOP=demo\n"
    assert marker.read_text(encoding="utf-8") == "ok"

    marker.unlink()
    rc2 = main(["-p", str(ws), "--no-hooks", "export", "demo", "-f", "custom-txt", "-o", str(out_f)])
    assert rc2 == 0
    assert not marker.exists()

    capsys.readouterr()
    rc3 = main(["-p", str(ws), "--plugin", str(plugin_file), "doctor", "--plugins"])
    assert rc3 == 0
    out_txt = capsys.readouterr().out
    assert "demo-plugin" in out_txt
    assert "custom-txt" in out_txt
