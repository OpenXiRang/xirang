"""uv venv 隔离硬件环境、ran sync、ran x 执行与 git worktree 集成测试。"""
import pathlib
import subprocess
import sys
import yaml

from xirang.cli import main as cli_main
from xirang_ws import env as wsenv


def _git(repo: pathlib.Path, *args: str) -> str:
    r = subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return r.stdout.strip()


def test_venv_exec_sync_and_git_worktree(tmp_path: pathlib.Path, capsys):
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    ip_dir = ws_dir / "uart"
    ip_dir.mkdir()
    (ip_dir / "ip.yaml").write_text(yaml.safe_dump({
        "name": "uart", "version": "0.1.0", "spec": "0.3", "kind": "ip",
        "contract": {"ctrl": {"aw": 8, "dw": 32}},
        "emit": [{"kind": "bsv", "package": "Uart", "module": "mkUart"}],
    }, sort_keys=False), encoding="utf-8")
    (ws_dir / "workspace.yaml").write_text(yaml.safe_dump({
        "xirang-workspace": 1,
        "members": ["*"],
        "env": {"CUSTOM_HW_FLAG": "golden_2026"},
    }, sort_keys=False), encoding="utf-8")

    # Initialize git repo for worktree test
    _git(ws_dir, "init", "-q")
    _git(ws_dir, "config", "user.name", "Test")
    _git(ws_dir, "config", "user.email", "test@example.com")
    _git(ws_dir, "add", ".")
    _git(ws_dir, "commit", "-q", "-m", "init ws")

    # 1. ran venv + check + ran x
    assert cli_main(["-p", str(ws_dir), "venv", "--pdk", "ics55"]) == 0
    vdir = ws_dir / ".xirang" / "venv"
    assert (vdir / "env.yaml").is_file()
    assert (vdir / "activate").is_file()
    assert cli_main(["-p", str(ws_dir), "venv", "--check"]) == 0

    out_marker = tmp_path / "env_dump.txt"
    rc = cli_main([
        "-p", str(ws_dir), "x", "--",
        sys.executable, "-c",
        f"import os, pathlib; pathlib.Path({str(out_marker)!r}).write_text("
        "os.environ['XIRANG_PDK'] + '|' + os.environ['CUSTOM_HW_FLAG'])",
    ])
    assert rc == 0
    assert out_marker.read_text() == "ics55|golden_2026"

    # 2. ran sync
    assert cli_main(["-p", str(ws_dir), "sync"]) == 0

    # 3. ran worktree add / list / remove
    wt_dir = tmp_path / "ws-branch"
    assert cli_main(["worktree", "--repo", str(ws_dir), "add", str(wt_dir), "-b", "feat/opt"]) == 0
    assert (wt_dir / "workspace.yaml").is_file()
    assert (wt_dir / ".xirang" / "venv" / "env.yaml").is_file()
    listed = wsenv.worktree_list(ws_dir)
    assert len(listed) == 2

    assert cli_main(["worktree", "--repo", str(ws_dir), "remove", str(wt_dir), "--force"]) == 0
    assert len(wsenv.worktree_list(ws_dir)) == 1
