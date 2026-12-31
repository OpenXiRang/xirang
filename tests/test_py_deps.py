"""XR-PY-001: single-package xirang subpackage AST layering and zero legacy xirang-* deps."""
import ast
import graphlib
import pathlib
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC_ROOT = ROOT / "src" / "xirang"

SUBPKG_LEVELS: dict[str, int] = {
    "core": 0,
    "back": 0,
    "solve": 1,
    "gen": 1,
    "formal": 1,
    "area": 2,
    "out": 2,
    "ws": 3,
    "flow": 3,
    "xirang": 4,
}


def _ast_subpkg_deps(sub_dir: pathlib.Path, own: str) -> set[str]:
    found: set[str] = set()
    files = sub_dir.rglob("*.py") if own != "xirang" else sub_dir.glob("*.py")
    for py_file in files:
        if "skel" in py_file.parts:
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    if parts[0] == "xirang":
                        tgt = parts[1] if len(parts) > 1 and parts[1] in SUBPKG_LEVELS else "xirang"
                        if tgt != own:
                            found.add(tgt)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                parts = node.module.split(".")
                if parts[0] == "xirang":
                    tgt = parts[1] if len(parts) > 1 and parts[1] in SUBPKG_LEVELS else "xirang"
                    if tgt != own:
                        found.add(tgt)
    return found


def test_xr_py_001_single_wheel_and_levels():
    doc = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = doc.get("project", {}).get("dependencies", [])
    assert not any(d.strip().startswith("xirang-") for d in deps), f"legacy xirang-* dep found: {deps}"
    scripts = doc.get("project", {}).get("scripts", {})
    assert "smu" not in scripts and "shoumu" not in scripts

    edges: dict[str, set[str]] = {}
    for name in SUBPKG_LEVELS:
        if name == "xirang":
            actual = _ast_subpkg_deps(SRC_ROOT, "xirang")
        elif (SRC_ROOT / name).is_dir():
            actual = _ast_subpkg_deps(SRC_ROOT / name, name)
        else:
            continue
        for dep in actual:
            assert SUBPKG_LEVELS[dep] < SUBPKG_LEVELS[name], f"level violation: {name} -> {dep}"
        edges[name] = actual

    order = list(graphlib.TopologicalSorter(edges).static_order())
    assert len(order) >= 9
