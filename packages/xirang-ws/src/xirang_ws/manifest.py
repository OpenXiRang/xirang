"""工作区清单：Yocto Poky / QEMU 风格的多层级递归工作区树。

父工作区可嵌套 `workspaces:`（带 `workspace.yaml` 的子工作区，或纯 IP 层目录），
同键冲突时父层覆盖子层；成环报 `XR-WS-001`，缺失报 `XR-WS-002`。
"""
import fnmatch
import pathlib
from dataclasses import dataclass, field

import yaml

from xirang_core import diag
from xirang_core.lock import resolve_deps, verify_lock
from xirang_core.manifest import Bad, Loc, Pkg, load, where

NAME = "workspace.yaml"
TOP_KEYS = {
    "xirang-workspace", "members", "workspaces",
    "defaults", "deps", "env", "diagnostics",
    "plugins", "hooks", "patch", "fragments", "tasks", "__path__",
}
VERSION = 1


@dataclass(slots=True)
class Workspace:
    root: pathlib.Path
    members: list[str]
    defaults: dict[str, object]
    doc: Loc
    diagnostics: dict
    plugins: list
    hooks_map: dict
    patch: dict
    fragments: dict
    workspaces: list[str] = field(default_factory=list)
    deps: dict[str, object] = field(default_factory=dict)
    env: dict[str, object] = field(default_factory=dict)
    tasks: dict[str, object] = field(default_factory=dict)
    children: list["Workspace"] = field(default_factory=list)

    @property
    def path(self) -> str:
        return str(self.root / NAME)

    def all_roots(self) -> list[pathlib.Path]:
        """按前序遍历返回本工作区及所有子工作区/层目录（去重保序）。"""
        seen: dict[pathlib.Path, None] = {self.root: None}
        for ch in self.children:
            for r in ch.all_roots():
                seen.setdefault(r, None)
        return list(seen)

    def _merge_map(self, attr: str) -> dict:
        out: dict = {}
        for ch in self.children:
            out.update(ch._merge_map(attr))
        out.update(getattr(self, attr))
        return out

    def effective_defaults(self) -> dict[str, object]:
        return self._merge_map("defaults")

    def effective_deps(self) -> dict[str, object]:
        return self._merge_map("deps")

    def effective_patch(self) -> dict[str, object]:
        return self._merge_map("patch")

    def effective_env(self) -> dict[str, object]:
        return self._merge_map("env")

    def effective_fragments(self) -> dict[str, dict]:
        return {k: dict(v) for k, v in self._merge_map("fragments").items()}

    def effective_tasks(self) -> dict[str, dict]:
        return {k: dict(v) for k, v in self._merge_map("tasks").items()}

    def effective_diagnostics(self) -> dict:
        out: dict = {}
        for ch in self.children:
            for k, v in ch.effective_diagnostics().items():
                out[k] = list(dict.fromkeys([*(out.get(k) or []), *v])) if isinstance(v, list) else v
        for k, v in self.diagnostics.items():
            out[k] = list(dict.fromkeys([*(out.get(k) or []), *v])) if isinstance(v, list) else v
        return out

    def effective_plugins(self) -> list:
        out: list = []
        for src in [*[p for ch in self.children for p in ch.effective_plugins()], *self.plugins]:
            if src not in out:
                out.append(src)
        return out

    def effective_hooks(self) -> dict:
        out: dict = {}
        for ch in self.children:
            for ev, hs in ch.effective_hooks().items():
                out.setdefault(ev, []).extend(hs)
        for ev, hs in self.hooks_map.items():
            out.setdefault(ev, []).extend(hs)
        return out

    def origin(self, key: str) -> str:
        if key in self.defaults:
            return where(self.doc.get("defaults"), key, self.path)
        for ch in reversed(self.children):
            if key in ch.effective_defaults():
                return ch.origin(key)
        return self.path

    def wanted(self, name: str) -> bool:
        if any(fnmatch.fnmatchcase(name, m) for m in self.members):
            return True
        return any(ch.wanted(name) for ch in self.children)

    def knobs(self, pkg: str) -> dict[str, object]:
        """这个包在工作区树中拿到的最终默认值（父层覆盖子层）。"""
        eff = self.effective_defaults()
        return {k.partition(".")[2]: v for k, v in eff.items()
                if k.partition(".")[0] == pkg}

    def hooks(self, event: str | None = None):
        eff = self.effective_hooks()
        if event is None:
            return eff
        return list(eff.get(event) or [])

    def tree_lines(self, indent: int = 0) -> list[str]:
        pad = "  " * indent
        kind = "workspace" if (self.root / NAME).exists() else "layer"
        lines = [f"{pad}- {self.root.name} ({kind}: {self.root})"]
        for ch in self.children:
            lines.extend(ch.tree_lines(indent + 1))
        return lines


def read(root: pathlib.Path, _seen: frozenset[pathlib.Path] | None = None) -> Workspace:
    root = pathlib.Path(root).resolve()
    trail = _seen or frozenset()
    if root in trail:
        raise Bad(f"XR-WS-001 工作区树存在循环引用：{root}")
    trail = trail | {root}

    doc = load(root / NAME)
    if unknown := set(doc) - TOP_KEYS:
        raise Bad(f"{root / NAME}: 不认识的键 {sorted(unknown)}——"
                  f"写错的键会被默默忽略")
    if doc.get("xirang-workspace") != VERSION:
        raise Bad(f"{root / NAME}: 头一行要写 xirang-workspace: {VERSION}")
    members = doc.get("members")
    if members is None:
        members = ["*"]
    if not isinstance(members, list) or not all(isinstance(m, str) for m in members):
        raise Bad(f"{root / NAME}: members 要是一串名字或通配")
    defaults = doc.get("defaults") or {}
    for k in defaults:
        if "." not in k:
            raise Bad(f"{root / NAME}: defaults 的键要写成 <包名>.<旋钮>，"
                      f"收到 {k!r}——不带包名就不知道该压给谁")
    over = doc.get("diagnostics") or {}
    if not isinstance(over, dict):
        raise Bad(f"{root / NAME}: diagnostics 应是映射")
    for key in diag.SUGAR:
        if key in over and not isinstance(over[key], list):
            raise Bad(f"{root / NAME}: diagnostics 的 {key} 是检查号列表")
    for code, lv in diag.flatten(over).items():
        if not diag.known(code):
            raise Bad(f"{root / NAME}: diagnostics 里不认识的检查号 {code}")
        if diag.level_of(lv) is None:
            raise Bad(f"{root / NAME}: {code} 的级别 {lv} 不认识")
    pls = doc.get("plugins") or []
    if not isinstance(pls, list):
        raise Bad(f"{root / NAME}: plugins 应是列表")
    hks = doc.get("hooks") or {}
    if not isinstance(hks, dict):
        raise Bad(f"{root / NAME}: hooks 应是映射")
    from xirang_core.ext import HOOK_EVENTS
    for ev in hks:
        if ev not in HOOK_EVENTS:
            raise Bad(f"XR-PLUG-003 {root / NAME}: hooks 写了未知事件 {ev!r}")
    patch = doc.get("patch") or {}
    if not isinstance(patch, dict):
        raise Bad(f"{root / NAME}: patch 应是映射")
    frags = doc.get("fragments") or {}
    if not isinstance(frags, dict) or any(not isinstance(v, dict) for v in frags.values()):
        raise Bad(f"{root / NAME}: fragments 应是「片段名 -> 旋钮映射」")

    deps = doc.get("deps") or {}
    if not isinstance(deps, dict):
        raise Bad(f"{root / NAME}: deps 应是映射")
    env = doc.get("env") or {}
    if not isinstance(env, dict):
        raise Bad(f"{root / NAME}: env 应是映射")

    raw_children = list(doc.get("workspaces") or [])
    if not all(isinstance(c, str) for c in raw_children):
        raise Bad(f"{root / NAME}: workspaces 要是路径字符串列表")
    children: list[Workspace] = []
    for rel in raw_children:
        cdir = (root / rel).resolve()
        if not cdir.is_dir():
            raise Bad(f"XR-WS-002 {root / NAME}: 子工作区或层目录不存在：{cdir}")
        if cdir in trail:
            raise Bad(f"XR-WS-001 工作区树存在循环引用：{cdir}")
        if (cdir / NAME).exists():
            children.append(read(cdir, trail))
        else:
            children.append(Workspace(
                root=cdir, members=["*"], defaults={}, doc={},
                diagnostics={}, plugins=[], hooks_map={},
                patch={}, fragments={}, workspaces=[], deps={}, env={},
                children=[],
            ))

    return Workspace(
        root=root, members=members, defaults=dict(defaults), doc=doc,
        diagnostics=dict(over), plugins=list(pls), hooks_map=dict(hks),
        patch=dict(patch), fragments={k: dict(v) for k, v in frags.items()},
        workspaces=raw_children, deps=dict(deps), env=dict(env),
        children=children,
    )


def find(roots: list[pathlib.Path]) -> Workspace | None:
    return next((read(d) for d in roots if (d / NAME).exists()), None)


def status(ws: Workspace | None, index: dict[str, Pkg]) -> list[str]:
    """推之前该看的那一眼：清单、源码、锁三者对不对得上。"""
    out: list[str] = []
    if ws is None:
        return ["没有 workspace.yaml——包靠命令行 -p 找，没有清单就没有 status"]

    for m in ws.members:
        if not any(c in m for c in "*?[") and m not in index:
            out.append(f"清单里写着 {m}，工作区里找不到")
    out += [f"{n} 在工作区里，清单却没写它" for n in sorted(index)
            if not ws.wanted(n)]
    eff_defaults = ws.effective_defaults()
    out += [f"defaults 压的 {k} 不在工作区里" for k in sorted(eff_defaults)
            if k.partition(".")[0] not in index]

    ws_deps = ws.effective_deps()
    ws_patches = ws.effective_patch()
    for name, pkg in sorted(index.items()):
        try:
            resolved = resolve_deps(pkg, index, ws_deps=ws_deps, ws_patches=ws_patches)
        except Bad as e:
            out.append(f"{name}: {e}")
            continue
        lock = pkg.root / "xirang.lock"
        if not lock.exists():
            continue
        doc = yaml.safe_load(lock.read_text(encoding="utf-8"))
        out += [f"{name}: {p}" for p in verify_lock(doc, resolved)]
    return out
