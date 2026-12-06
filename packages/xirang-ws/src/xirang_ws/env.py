"""隔离硬件环境（uv venv 语义）、工作区同步与 git worktree 管理。"""
import os
import pathlib
import shutil
import subprocess
from collections.abc import Callable

import yaml

from xirang_core.manifest import Bad, Pkg

from .manifest import Workspace, status as ws_status

VENV_DIR = ".xirang/venv"
ToolProbe = Callable[[], dict[str, dict[str, str]]]


def _fallback_probe() -> dict[str, dict[str, str]]:
    tools: dict[str, dict[str, str]] = {}
    for t in ("bsc", "yosys", "ecc", "iverilog", "verilator", "dtc", "mkimage", "uv", "python3"):
        if exe := shutil.which(t):
            tools[t] = {"path": exe, "version": "在"}
    return tools


def create_venv(
    root: pathlib.Path,
    venv_dir: pathlib.Path | None = None,
    ws: Workspace | None = None,
    pdk: str | None = None,
    extra_paths: list[pathlib.Path] | None = None,
    tools_probe: ToolProbe | None = None,
) -> pathlib.Path:
    root = pathlib.Path(root).resolve()
    vdir = (pathlib.Path(venv_dir) if venv_dir else root / VENV_DIR).resolve()
    vdir.mkdir(parents=True, exist_ok=True)

    roots = [str(r) for r in (ws.all_roots() if ws else [root])]
    for ep in extra_paths or ():
        s = str(pathlib.Path(ep).resolve())
        if s not in roots:
            roots.append(s)

    probe = tools_probe or _fallback_probe
    env_vars = dict(ws.effective_env()) if ws else {}
    doc = {
        "xirang-venv": 1,
        "root": str(root),
        "pdk": pdk or env_vars.get("pdk", "ics55"),
        "roots": roots,
        "env": env_vars,
        "tools": probe(),
    }
    (vdir / "env.yaml").write_text(
        yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    act = [
        "#!/usr/bin/env sh",
        f'export XIRANG_VENV="{vdir}"',
        f'export XIRANG_PATHS="{os.pathsep.join(roots)}"',
        f'export XIRANG_PDK="{doc["pdk"]}"',
    ]
    for k, v in env_vars.items():
        if isinstance(k, str) and k.isidentifier():
            act.append(f'export {k}="{v}"')
    (vdir / "activate").write_text("\n".join(act) + "\n", encoding="utf-8")
    return vdir


def load_venv(venv_dir: pathlib.Path) -> dict:
    p = pathlib.Path(venv_dir).resolve() / "env.yaml"
    if not p.is_file():
        raise Bad(f"找不到隔离环境 {p}——先跑一次 ran venv")
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def check_venv(venv_dir: pathlib.Path, tools_probe: ToolProbe | None = None) -> list[str]:
    doc = load_venv(venv_dir)
    current = (tools_probe or _fallback_probe)()
    issues: list[str] = []
    for name, info in (doc.get("tools") or {}).items():
        if name not in current:
            issues.append(f"XR-ENV-001 隔离环境钉住的工具 {name} 现在找不到了")
            continue
        cur_v = current[name].get("version")
        if cur_v != info.get("version"):
            issues.append(
                f"XR-ENV-001 工具 {name} 版本漂移：环境记 {info.get('version')}，当前 {cur_v}"
            )
    return issues


def exec_in_venv(venv_dir: pathlib.Path, argv: list[str], cwd: pathlib.Path | None = None) -> int:
    if not argv:
        raise Bad("ran x 需要要执行的命令，如 ran x bsc -v")
    doc = load_venv(venv_dir)
    env = os.environ.copy()
    env["XIRANG_VENV"] = str(pathlib.Path(venv_dir).resolve())
    env["XIRANG_PATHS"] = os.pathsep.join(doc.get("roots") or [])
    env["XIRANG_PDK"] = str(doc.get("pdk") or "ics55")
    for k, v in (doc.get("env") or {}).items():
        if isinstance(k, str):
            env[k] = str(v)
    return subprocess.run(argv, cwd=cwd, env=env).returncode


def sync_workspace(
    ws: Workspace | None,
    index: dict[str, Pkg],
    venv_dir: pathlib.Path | None = None,
    tools_probe: ToolProbe | None = None,
) -> list[str]:
    if ws is None:
        raise Bad("没有找到 workspace.yaml，无法执行 sync")
    problems = ws_status(ws, index)
    if venv_dir and (pathlib.Path(venv_dir) / "env.yaml").is_file() and not problems:
        create_venv(ws.root, venv_dir=venv_dir, ws=ws, tools_probe=tools_probe)
    return problems


def worktree_add(repo_root: pathlib.Path, target_path: pathlib.Path,
                 ref: str | None = None, new_branch: str | None = None,
                 init_venv: bool = True, tools_probe: ToolProbe | None = None) -> pathlib.Path:
    repo_root = pathlib.Path(repo_root).resolve()
    target = pathlib.Path(target_path).resolve()
    cmd = ["git", "-C", str(repo_root), "worktree", "add"]
    if new_branch:
        cmd += ["-b", new_branch]
    cmd.append(str(target))
    if ref:
        cmd.append(ref)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise Bad(f"git worktree add 失败：{r.stderr.strip() or r.stdout.strip()}")
    if init_venv:
        from .manifest import find as find_ws
        ws = find_ws([target])
        create_venv(target, ws=ws, tools_probe=tools_probe)
    return target


def worktree_list(repo_root: pathlib.Path) -> list[dict[str, str]]:
    r = subprocess.run(["git", "-C", str(pathlib.Path(repo_root).resolve()),
                        "worktree", "list", "--porcelain"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise Bad(f"git worktree list 失败：{r.stderr.strip()}")
    items: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    for ln in r.stdout.splitlines():
        if not ln.strip():
            if cur:
                items.append(cur)
                cur = {}
            continue
        k, _, v = ln.partition(" ")
        cur[k] = v.strip()
    if cur:
        items.append(cur)
    return items


def worktree_remove(repo_root: pathlib.Path, target_path: pathlib.Path,
                    force: bool = False) -> None:
    cmd = ["git", "-C", str(pathlib.Path(repo_root).resolve()), "worktree", "remove"]
    if force:
        cmd.append("--force")
    cmd.append(str(pathlib.Path(target_path).resolve()))
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise Bad(f"git worktree remove 失败：{r.stderr.strip() or r.stdout.strip()}")
