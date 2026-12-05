"""Kconfig 的回程：`menuconfig` 改完的 `.config` 读回模型。

去程在 `export.py`。名字**不可逆解**——`_sym` 用下划线拼接、把连字符也换成下划线、
还全大写，`SUB_GPIOA_NUMPINS` 切不出唯一解，`numPins` 也恢复不了驼峰。所以回来的
时候不解析名字，而是把去程再走一遍、边走边查 `symtab` 那张表。

解析 `.config` 交给 `kconfiglib`——它认得 `depends on`、range 与 choice 的语义，
自己写一个只会在第一个 `depends` 上翻车。
"""
import pathlib
import tempfile
import tomllib

import yaml

from xirang_core import ext
from xirang_core.manifest import Bad
from xirang_core.model import Candidate, Resolved

from .export import symtab, to_kconfig, walk


def read(dotconfig, res: Resolved, pkgs) -> Resolved:
    """把 `.config` 里的取值贴回 `res`，原地改，并把来源记成那个文件。"""
    try:
        import kconfiglib
    except ImportError as e:
        raise Bad("读 .config 要 kconfiglib——把它加进 xirang-out 的依赖") from e

    dotconfig = pathlib.Path(dotconfig).resolve()
    if not dotconfig.is_file():
        raise Bad(f"找不到 {dotconfig}")

    picked: dict[tuple[tuple[str, ...], str], object] = {}
    with tempfile.TemporaryDirectory() as d:
        kf = pathlib.Path(d) / "Kconfig"
        kf.write_text(to_kconfig(res, pkgs), encoding="utf-8")
        kc = kconfiglib.Kconfig(str(kf), warn=False)
        kc.load_config(str(dotconfig))
        for sym, (path, knob, val) in symtab(res, pkgs).items():
            s = kc.syms.get(sym)
            if s is None:
                continue
            match s.type:
                case kconfiglib.BOOL if val:
                    if s.tri_value:          # choice 选中的那一档
                        picked[path, knob] = val
                case kconfiglib.BOOL:
                    picked[path, knob] = bool(s.tri_value)
                case kconfiglib.INT:
                    picked[path, knob] = int(s.str_value)

    seen = {path: inst for path, inst, _, _ in walk(res, pkgs)}
    for (path, knob), v in picked.items():
        inst = seen.get(path)
        if inst is None or knob not in inst.values:
            continue
        cur = inst.values[knob]
        if cur.value == v:
            continue
        cur.value = v
        cur.winner = Candidate("cli", v, str(dotconfig))
    return res


def read_toml(toml_path, res: Resolved, pkgs) -> Resolved:
    """导入 Vortex `VX_config.toml` 或同构 TOML 配置片段。"""
    p = pathlib.Path(toml_path).resolve()
    if not p.is_file():
        raise Bad(f"找不到 {p}")
    data = tomllib.loads(p.read_text(encoding="utf-8"))
    by_name = {inst.name: inst for _, inst in res.walk()}
    for k, v in data.items():
        if isinstance(v, dict) and k in by_name:
            inst = by_name[k]
            for kk, vv in v.items():
                if kk in inst.values and inst.values[kk].value != vv:
                    inst.values[kk].value = vv
                    inst.values[kk].winner = Candidate("cli", vv, str(p))
        elif len(res.instances) == 1 and k in res.instances[0].values:
            cur = res.instances[0].values[k]
            if cur.value != v:
                cur.value = v
                cur.winner = Candidate("cli", v, str(p))
    return res


def read_any(path, res: Resolved, pkgs) -> Resolved:
    """按扩展名统一导入 `.config`、`.toml`（`VX_config.toml`）或 `resolved.yaml`。"""
    p = pathlib.Path(path).resolve()
    if not p.is_file():
        raise Bad(f"找不到 {p}")
    suf = p.suffix.lower()
    if suf == ".toml":
        return read_toml(p, res, pkgs)
    if suf in (".yaml", ".yml"):
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        by_name = {inst.name: inst for _, inst in res.walk()}
        raw_insts = doc.get("instances")
        if isinstance(raw_insts, dict):
            for iname, kv in raw_insts.items():
                if iname in by_name and isinstance(kv, dict):
                    for kk, vv in kv.items():
                        val = vv.get("value") if isinstance(vv, dict) and "value" in vv else vv
                        if kk in by_name[iname].values and by_name[iname].values[kk].value != val:
                            by_name[iname].values[kk].value = val
                            by_name[iname].values[kk].winner = Candidate("cli", val, str(p))
        return res
    return read(p, res, pkgs)


def savedefconfig(res: Resolved, pkgs) -> dict:
    """导出相对 `bsv-default` 的最小差异集。"""
    out: dict = {}
    for _, inst in res.walk():
        pkg = pkgs.get(inst.of)
        knobs = pkg.knobs() if pkg else {}
        diff = {}
        for k, v in inst.values.items():
            default = (knobs.get(k) or {}).get("default")
            if v.value != default:
                diff[k] = v.value
        if diff:
            out[inst.name] = diff
    return {"top": res.top, "bus": res.bus, "instances": out}


def olddefconfig(path, res: Resolved, pkgs) -> tuple[Resolved, list[str], list[str]]:
    """读入旧配置，新增旋钮保留默认值，返回 `(res, 新增列表, 废弃列表)`。"""
    p = pathlib.Path(path).resolve()
    if not p.is_file():
        raise Bad(f"找不到 {p}")
    seen_old: set[str] = set()
    if p.suffix.lower() in (".yaml", ".yml"):
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        for iname, kv in (doc.get("instances") or {}).items():
            if isinstance(kv, dict):
                for kk in kv:
                    seen_old.add(f"{iname}.{kk}")
        read_any(p, res, pkgs)
    elif p.suffix.lower() == ".toml":
        doc = tomllib.loads(p.read_text(encoding="utf-8"))
        for k, v in doc.items():
            if isinstance(v, dict):
                for kk in v:
                    seen_old.add(f"{k}.{kk}")
            else:
                seen_old.add(f"{res.top}.{k}")
        read_toml(p, res, pkgs)
    else:
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("CONFIG_") and "=" in line:
                seen_old.add(line.split("=", 1)[0][7:])
        read(p, res, pkgs)
        stab = symtab(res, pkgs)
        all_paths = {f"{'.'.join(path)}.{knob}" for path, knob, _ in stab.values()}
        old_matched = {f"{'.'.join(stab[s][0])}.{stab[s][1]}" for s in seen_old if s in stab}
        dropped = sorted(s for s in seen_old if s not in stab)
        added = sorted(all_paths - old_matched)
        return res, added, dropped

    all_paths = {f"{inst.name}.{k}" for _, inst in res.walk() for k in inst.values}
    added = sorted(all_paths - seen_old)
    dropped = sorted(seen_old - all_paths)
    return res, added, dropped


def apply_preset(res: Resolved, pkgs, preset: str) -> Resolved:
    """按 kconfiglib 语义求解 `alldef` / `allyes` / `allno`。"""
    if preset not in ("alldef", "allyes", "allno"):
        raise Bad(f"不支持的预设 {preset!r}，可选 alldef / allyes / allno")
    for _, inst in res.walk():
        pkg = pkgs.get(inst.of)
        if pkg is None:
            continue
        knobs = pkg.knobs()
        for k, v in inst.values.items():
            if v.forced_by == "chip lock":
                continue
            spec = knobs.get(k) or {}
            t = spec.get("type")
            if preset == "alldef":
                nv = spec.get("default", v.value)
            elif preset == "allyes":
                if t == "bool":
                    nv = True
                elif t == "int" and spec.get("range"):
                    nv = spec["range"][1]
                elif t == "choice" and spec.get("values"):
                    nv = spec["values"][-1]
                else:
                    nv = v.value
            else:
                if t == "bool":
                    nv = False
                elif t == "int" and spec.get("range"):
                    nv = spec["range"][0]
                elif t == "choice" and spec.get("values"):
                    nv = spec["values"][0]
                else:
                    nv = v.value
            if v.value != nv:
                v.value = nv
                v.winner = Candidate("cli", nv, f"preset:{preset}")
        for k, spec in knobs.items():
            if spec.get("type") != "bool":
                continue
            for dep in spec.get("depends") or []:
                if dep in inst.values and inst.values[dep].value is False and inst.values[k].value is not False:
                    inst.values[k].value = False
                    inst.values[k].forced_by = f"depends on {dep}"
    return res


ext.REGISTRY.register_importer(
    ext.ImporterSpec("kconfig", ".config", "kconfiglib .config 导入", read),
    override=True,
)
ext.REGISTRY.register_importer(
    ext.ImporterSpec("vx_toml", ".toml", "Vortex VX_config.toml 导入", read_toml),
    override=True,
)
