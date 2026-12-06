"""工作区：包在哪、有哪些（支持多层级递归工作区树）。"""
import pathlib

from xirang_core.manifest import Bad, Pkg

from .manifest import Workspace, find as find_ws


def roots(paths) -> list[pathlib.Path]:
    return [pathlib.Path(p).resolve() for p in (paths or ["."])]


def _scan(search: list[pathlib.Path], strict: bool) -> dict[str, Pkg]:
    out: dict[str, Pkg] = {}
    for d in search:
        if not d.is_dir():
            continue
        for p in sorted(d.iterdir()) if strict else d.iterdir():
            if not (p / "ip.yaml").exists():
                continue
            pk = Pkg(p)
            if strict and pk.name in out and out[pk.name].root != p:
                raise Bad(f"包名 {pk.name} 出现两次：{out[pk.name].root} 与 {p}")
            out[pk.name] = pk
    return out


def index(search: list[pathlib.Path], ws: Workspace | None = None) -> dict[str, Pkg]:
    scan = list(dict.fromkeys([*search, *(ws.all_roots() if ws else [])]))
    got = _scan(scan, strict=True)
    return {n: p for n, p in got.items() if ws.wanted(n)} if ws else got


def load_all(search: list[pathlib.Path]) -> dict[str, Pkg]:
    return _scan(search, strict=False)


def open_(paths) -> tuple[list[pathlib.Path], Workspace | None, dict[str, Pkg]]:
    """一次把搜索路径、工作区树与包索引都拿到。命令入口用这一个就够。"""
    search = roots(paths)
    ws = find_ws(search)
    return search, ws, index(search, ws)
