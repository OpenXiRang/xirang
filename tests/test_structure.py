"""解耦是有判据的：包级与模块级依赖图均必须无环，核心必须在底，命令行不许被任何人依赖。

写成脚本，结构才不会随时间烂掉。`uv run python tests/test_structure.py`
"""
import ast
import graphlib
import pathlib
import re
import sys
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parent.parent / "packages"
IMPORT = re.compile(r"^\s*(?:from|import)\s+(xirang[a-z_]*)", re.M)


def graph() -> dict[str, set[str]]:
    edges: dict[str, set[str]] = defaultdict(set)
    for d in sorted(p for p in ROOT.iterdir() if (p / "src").is_dir()):
        own = d.name.replace("-", "_")
        edges.setdefault(own, set())
        for f in (d / "src").rglob("*.py"):
            for m in IMPORT.finditer(f.read_text(encoding="utf-8")):
                if m.group(1) != own:
                    edges[own].add(m.group(1))
    return edges


def module_graph() -> dict[str, set[str]]:
    mods: dict[str, pathlib.Path] = {}
    for pkg in sorted(ROOT.iterdir()):
        src = pkg / "src"
        if not src.is_dir():
            continue
        for f in src.rglob("*.py"):
            mod = f.relative_to(src).with_suffix("").as_posix().replace("/", ".")
            mods[mod] = f
    adj: dict[str, set[str]] = {m: set() for m in mods}
    for m, f in mods.items():
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in mods and alias.name != m:
                        adj[m].add(alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    prefix = ".".join(m.split(".")[:-node.level])
                    base = f"{prefix}.{node.module}" if (prefix and node.module) else (node.module or prefix)
                else:
                    base = node.module or ""
                if base in mods and base != m:
                    adj[m].add(base)
                for alias in node.names:
                    cand = f"{base}.{alias.name}" if base else alias.name
                    if cand in mods and cand != m:
                        adj[m].add(cand)
    return adj


def main() -> int:
    edges = graph()
    mods = module_graph()
    bad: list[str] = []

    try:
        order = list(graphlib.TopologicalSorter(edges).static_order())
    except graphlib.CycleError as e:
        print(f"包级依赖图有环：{e}")
        return 1

    try:
        list(graphlib.TopologicalSorter(mods).static_order())
    except graphlib.CycleError as e:
        print(f"模块级依赖图有环：{e}")
        return 1

    if edges["xirang_core"]:
        bad.append(f"core 依赖了 {sorted(edges['xirang_core'])}——它该在最底下")
    if edges.get("xirang_solve", set()) - {"xirang_core"}:
        bad.append(f"solve 只能依赖 core，实际依赖了 {sorted(edges['xirang_solve'])}")
    if users := [n for n, deps in edges.items() if "xirang" in deps]:
        bad.append(f"{users} 依赖了命令行——命令行只该被人用，不该被包用")
    if edges["xirang_back"]:
        bad.append(f"back 依赖了 {sorted(edges['xirang_back'])}——"
                   f"它只驱动外部工具，不认识我们的数据模型")

    for line in bad:
        print(f"✘ {line}")
    if not bad:
        print("✔ " + " < ".join(order) + f" (modules={len(mods)}, cycles=0)")
    return 1 if bad else 0


def test_structure():
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
