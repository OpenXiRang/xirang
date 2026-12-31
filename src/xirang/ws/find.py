"""工作区：包在哪、有哪些（支持多层级递归工作区树）。"""
import pathlib
import yaml

from xirang.core.manifest import Bad, Pkg

from .manifest import Workspace, find as find_ws


def roots(paths) -> list[pathlib.Path]:
    return [pathlib.Path(p).resolve() for p in (paths or ["."])]


def _scan(search: list[pathlib.Path], strict: bool, *, check_files: bool = True) -> dict[str, Pkg]:
    out: dict[str, Pkg] = {}
    for d in search:
        if not d.is_dir():
            continue
        for p in sorted(d.iterdir()) if strict else d.iterdir():
            if not (p / "ip.yaml").exists():
                continue
            pk = Pkg(p, check_files=check_files)
            if strict and pk.name in out and out[pk.name].root != p:
                raise Bad(f"包名 {pk.name} 出现两次：{out[pk.name].root} 与 {p}")
            out[pk.name] = pk
    return out


def index(search: list[pathlib.Path], ws: Workspace | None = None, *, check_files: bool = True) -> dict[str, Pkg]:
    scan = list(dict.fromkeys([*search, *(ws.all_roots() if ws else [])]))
    got = _scan(scan, strict=True, check_files=check_files)
    return {n: p for n, p in got.items() if ws.wanted(n)} if ws else got


def load_all(search: list[pathlib.Path]) -> dict[str, Pkg]:
    return _scan(search, strict=False)


def load_org_index(path: pathlib.Path) -> dict[str, dict]:
    """读取 OpenXiRang/index 的 packages.yaml 逻辑包名映射表。"""
    f = path / "packages.yaml" if path.is_dir() else path
    if not f.is_file():
        return {}
    doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    pkgs = doc.get("packages")
    return dict(pkgs) if isinstance(pkgs, dict) else {}


def open_(paths, *, check_files: bool = True) -> tuple[list[pathlib.Path], Workspace | None, dict[str, Pkg]]:
    """一次把搜索路径、工作区树与包索引都拿到。命令入口用这一个就够。"""
    search = roots(paths)
    ws = find_ws(search)
    return search, ws, index(search, ws, check_files=check_files)
