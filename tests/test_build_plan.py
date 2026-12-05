import json
import pathlib

from xirang.cli import main


def test_build_plan_text_and_json_with_hooks(tmp_path: pathlib.Path, capsys):
    ws = tmp_path / "ws"
    ws.mkdir()
    pkg = ws / "demo"
    pkg.mkdir()
    (pkg / "ip.yaml").write_text(
        "name: demo\nversion: 0.1.0\nspec: '0.3'\n"
        "emit:\n"
        "  - kind: bsv\n    package: Demo\n    module: mkDemo\n"
        "    config_type: DemoCfg\n    interface: DemoIfc\n"
        "  - kind: verilog-flat\n    bus: apb4\n"
        "tasks:\n"
        "  pre: 'echo ok'\n"
        "hooks:\n"
        "  before_build:\n"
        "    - { task: pre, desc: 构建前自检 }\n",
        encoding="utf-8",
    )

    out_dir = tmp_path / "should_not_exist"
    rc = main(["-p", str(ws), "build", "demo", "-o", str(out_dir), "--plan"])
    assert rc == 0
    assert not out_dir.exists()
    text = capsys.readouterr().out
    assert "gen.wrap" in text
    assert "hook.before_build.0" in text
    assert "build.synth" in text

    rc_json = main(["-p", str(ws), "build", "demo", "-o", str(out_dir), "--plan", "--json"])
    assert rc_json == 0
    data = json.loads(capsys.readouterr().out)
    assert data["top"] == "demo"
    assert any(s["hook"] and s["stage"] == "before_build" for s in data["steps"])

    rc_no = main(["-p", str(ws), "--no-hooks", "build", "demo", "-o", str(out_dir), "--plan", "--json"])
    assert rc_no == 0
    data_no = json.loads(capsys.readouterr().out)
    assert not any(s["hook"] for s in data_no["steps"])
