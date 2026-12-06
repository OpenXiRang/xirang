"""清单改写工具：像 cargo add / rm 一样增删 ip.yaml 里的依赖。"""
import pathlib

import yaml

from xirang_core.manifest import Bad


def _load_ip(pkg_root: pathlib.Path) -> tuple[pathlib.Path, dict]:
    p = pathlib.Path(pkg_root).resolve() / "ip.yaml"
    if not p.is_file():
        raise Bad(f"找不到 {p}")
    doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise Bad(f"{p} 格式不对")
    return p, doc


def _dump_ip(p: pathlib.Path, doc: dict):
    p.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")


def add_dep(
    pkg_root: pathlib.Path,
    alias: str,
    *,
    package: str | None = None,
    version: str | None = None,
    path: str | None = None,
    git: str | None = None,
    rev: str | None = None,
    ref: str | None = None,
    branch: str | None = None,
    tag: str | None = None,
    workspace: bool = False,
) -> dict:
    p, doc = _load_ip(pkg_root)
    deps = dict(doc.get("deps") or {})
    spec: dict[str, object] = {}
    if workspace:
        spec["workspace"] = True
    if package:
        spec["package"] = package
    if version:
        spec["version"] = version
    if path:
        spec["path"] = path
    if git:
        spec["git"] = git
    if rev:
        spec["rev"] = rev
    if ref:
        spec["ref"] = ref
    if branch:
        spec["branch"] = branch
    if tag:
        spec["tag"] = tag

    if not spec:
        entry: object = "*"
    elif list(spec) == ["version"]:
        entry = str(spec["version"])
    else:
        entry = spec

    deps[alias] = entry
    doc["deps"] = deps
    _dump_ip(p, doc)
    return {alias: entry}


def rm_dep(pkg_root: pathlib.Path, alias: str) -> None:
    p, doc = _load_ip(pkg_root)
    deps = dict(doc.get("deps") or {})
    if alias not in deps:
        raise Bad(f"{p}: deps 里没有 {alias}")
    del deps[alias]
    if deps:
        doc["deps"] = deps
    else:
        doc.pop("deps", None)
    _dump_ip(p, doc)
