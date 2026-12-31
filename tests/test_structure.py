"""Subpackage and module dependency graphs must remain acyclic with strict layering."""
import ast
import graphlib
import pathlib
import sys

SRC_ROOT = pathlib.Path(__file__).resolve().parent.parent / "src" / "xirang"
SUBPKGS = ("core", "back", "solve", "gen", "formal", "area", "out", "ws", "flow")


def _subpkg_of(rel: pathlib.Path) -> str:
    parts = rel.parts
    if len(parts) >= 2 and parts[0] in SUBPKGS:
        return parts[0]
    return "xirang"


def graph() -> dict[str, set[str]]:
    edges: dict[str, set[str]] = {p: set() for p in SUBPKGS}
    edges["xirang"] = set()
    for f in sorted(SRC_ROOT.rglob("*.py")):
        if "skel" in f.parts:
            continue
        rel = f.relative_to(SRC_ROOT)
        own = _subpkg_of(rel)
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            target = None
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    if parts[0] == "xirang":
                        target = parts[1] if len(parts) > 1 and parts[1] in SUBPKGS else "xirang"
                        if target != own:
                            edges[own].add(target)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                parts = node.module.split(".")
                if parts[0] == "xirang":
                    target = parts[1] if len(parts) > 1 and parts[1] in SUBPKGS else "xirang"
                    if target != own:
                        edges[own].add(target)
    return {k: v for k, v in edges.items() if (SRC_ROOT / k).is_dir() or k == "xirang"}


def module_graph() -> dict[str, set[str]]:
    mods: dict[str, pathlib.Path] = {}
    for f in sorted(SRC_ROOT.rglob("*.py")):
        if "skel" in f.parts:
            continue
        mod = "xirang." + f.relative_to(SRC_ROOT).with_suffix("").as_posix().replace("/", ".")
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
        print(f"subpackage cycle: {e}")
        return 1

    try:
        list(graphlib.TopologicalSorter(mods).static_order())
    except graphlib.CycleError as e:
        print(f"module cycle: {e}")
        return 1

    if edges.get("core"):
        bad.append(f"core depends on {sorted(edges['core'])}")
    if edges.get("solve", set()) - {"core"}:
        bad.append(f"solve may only depend on core, got {sorted(edges['solve'])}")
    if users := [n for n, deps in edges.items() if "xirang" in deps]:
        bad.append(f"{users} depends on CLI root")
    if edges.get("back"):
        bad.append(f"back depends on {sorted(edges['back'])}")
    if edges.get("formal", set()) - {"core", "back"}:
        bad.append(f"formal may only depend on core/back, got {sorted(edges['formal'])}")

    for line in bad:
        print(f"FAIL: {line}")
    if not bad:
        print("OK " + " < ".join(order) + f" (modules={len(mods)}, cycles=0)")
    return 1 if bad else 0


def test_structure():
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
