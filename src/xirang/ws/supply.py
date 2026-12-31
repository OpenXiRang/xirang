"""工业供应链、离线交付、许可证防火墙、可复现审计与设计空间探索。"""
import hashlib
import json
import pathlib
import shutil

from xirang.core.lock import make_lock, resolve_deps, write_lock
from xirang.core.manifest import Bad, Pkg
from xirang.gen.check import check_bsv_shadowing, check_dip_purity, check_tech_purity

BUS_PKGS = frozenset({"amba", "tilelink", "wishbone", "obi", "avalon", "ucie"})
PDK_LEAK_NEEDLES = ("ics55_", "sky130_", "sg13g2_", "gf180mcu_", "tc_io_", "S55N", "SP22")
PERMISSIVE_LICS = frozenset({"MIT", "BSD-2-Clause", "BSD-3-Clause", "ISC", "Apache-2.0", "MulanPSL-2.0",
                             "MIT OR Apache-2.0 OR MulanPSL-2.0"})
COPYLEFT_LICS = frozenset({"GPL-2.0", "GPL-3.0", "AGPL-3.0", "CC-BY-SA-4.0", "NONE", ""})


def vendor_workspace(pkgs: dict[str, Pkg], dest: pathlib.Path) -> pathlib.Path:
    """将全部包源码与清单物化至 vendor/ 目录，支撑全断网服务器构建。"""
    dest.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for name, pkg in sorted(pkgs.items()):
        target = dest / name
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(pkg.root, target, ignore=shutil.ignore_patterns(".git", "build", ".xirang", "__pycache__"))
        h = hashlib.sha256()
        for f in sorted(target.rglob("*")):
            if f.is_file():
                h.update(f.relative_to(target).as_posix().encode())
                h.update(f.read_bytes())
        manifest[name] = h.hexdigest()[:16]
    (dest / "vendor.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return dest


def sync_workspace_offline(vendor_dir: pathlib.Path) -> tuple[bool, list[str]]:
    """离线校验 vendor/ 源码摘要完整性。"""
    vf = vendor_dir / "vendor.json"
    if not vf.is_file():
        raise Bad(f"XR-LOCK-001 离线目录 {vendor_dir} 缺少 vendor.json")
    expected = json.loads(vf.read_text(encoding="utf-8"))
    errs = []
    for name, exp_hash in expected.items():
        target = vendor_dir / name
        if not target.is_dir():
            errs.append(f"XR-LOCK-001 离线包 {name} 缺失")
            continue
        h = hashlib.sha256()
        for f in sorted(target.rglob("*")):
            if f.is_file():
                h.update(f.relative_to(target).as_posix().encode())
                h.update(f.read_bytes())
        if h.hexdigest()[:16] != exp_hash:
            errs.append(f"XR-LOCK-001 离线包 {name} 摘要不一致")
    return not errs, errs


def update_lock(pkg: Pkg, pkgs: dict[str, Pkg]) -> dict:
    """更新装配锁文件并返回变更摘要。"""
    p = pkg.root / "xirang.lock"
    old = p.read_text(encoding="utf-8") if p.is_file() else ""
    resolved = resolve_deps(pkg, pkgs)
    write_lock(make_lock(pkg, resolved, pkg.root.parent), p)
    new = p.read_text(encoding="utf-8")
    return {"lockfile": str(p), "changed": old != new}


def audit_workspace(pkgs: dict[str, Pkg], *, view: str = "syn") -> list[dict]:
    """执行四档流片许可证防火墙、成熟度证据、CRLF 行尾与叶子总线依赖审计。"""
    findings: list[dict] = []
    for name, pkg in sorted(pkgs.items()):
        ident = pkg.ip.get("identity") or {}
        lic = str(ident.get("license") or "MIT OR Apache-2.0 OR MulanPSL-2.0").strip()
        if view in ("syn", "asic") and lic.upper() in COPYLEFT_LICS:
            findings.append({"code": "XR-LIC-001", "level": "error", "pkg": name,
                             "message": f"流片视图 {view} 禁用传染性或无许可证仓库: {lic}"})
        elif "SOLDERPAD" in lic.upper():
            findings.append({"code": "XR-LIC-001", "level": "warn", "pkg": name,
                             "message": f"Solderpad-0.51 需流片人工确认并记入 NOTICE: {lic}"})

        mat = ident.get("maturity")
        if mat == "asic-ready" and not ((pkg.ip.get("area") or {}).get("measured")):
            findings.append({"code": "XR-MAT-001", "level": "error", "pkg": name,
                             "message": "声明 asic-ready 但缺少 area.measured 实测证据"})

        if pkg.ip.get("kind", "ip") == "ip" and not pkg.ip.get("instances"):
            deps = pkg.ip.get("deps") or {}
            bad_bus = [d for d in deps if d in BUS_PKGS]
            if bad_bus:
                findings.append({"code": "XR-DEP-006", "level": "error", "pkg": name,
                                 "message": f"叶子 IP 不得直接依赖总线包: {bad_bus}"})
                findings.append({"code": "XR-DIP-001", "level": "error", "pkg": name,
                                 "message": f"生产 deps 违反依赖倒置直连总线 {bad_bus}，请移至 dev_deps"})

        for sub in ("ip.yaml", "regmap.yaml"):
            fp = pkg.root / sub
            if fp.is_file() and b"\r\n" in fp.read_bytes():
                findings.append({"code": "XR-SRC-005", "level": "error", "pkg": name,
                                 "file": str(fp), "message": f"{sub} 含 CRLF 行尾，会毒化锁摘要"})
        hw = pkg.root / "hwsrc"
        if hw.is_dir():
            for f in hw.rglob("*"):
                if not f.is_file():
                    continue
                raw = f.read_bytes()
                if b"\r\n" in raw:
                    findings.append({"code": "XR-SRC-005", "level": "error", "pkg": name,
                                     "file": str(f), "message": f"{f.name} 含 CRLF 行尾"})
                if not pkg.is_target and f.suffix in (".bsv", ".bs", ".v", ".sv", ".vhd"):
                    txt = raw.decode("utf-8", errors="ignore")
                    leaked = [n for n in PDK_LEAK_NEEDLES if n in txt]
                    if leaked:
                        findings.append({"code": "XR-TECH-001", "level": "error", "pkg": name,
                                         "file": str(f),
                                         "message": f"{f.name} 非 target 包直连具体工艺原语: {leaked}"})
    return findings


def reprotest(pkg: Pkg, pkgs: dict[str, Pkg]) -> tuple[bool, dict]:
    """在两个独立临时目录生成两次，验证产物 SHA-256 逐字节一致。"""
    import tempfile
    from xirang.core.resolve import resolve
    from xirang.gen.regmap import generate as gen_regmap
    from xirang.out.doc import to_doc
    import yaml

    res = resolve(pkg.name, [pkg.root.parent])
    hashes = []
    for _ in range(2):
        with tempfile.TemporaryDirectory() as td:
            d = pathlib.Path(td)
            h = hashlib.sha256()
            h.update(yaml.safe_dump(to_doc(res), sort_keys=True).encode())
            if pkg.regmap:
                gen_regmap(pkg, d / "hw", d / "sw")
                for f in sorted(d.rglob("*")):
                    if f.is_file():
                        h.update(f.name.encode())
                        h.update(f.read_bytes())
            hashes.append(h.hexdigest())
    return hashes[0] == hashes[1], {"run1": hashes[0], "run2": hashes[1]}


def clean_artifacts(root_dir: pathlib.Path) -> list[str]:
    removed = []
    for rel in ("build", ".xirang/cache"):
        p = root_dir / rel
        if p.exists():
            shutil.rmtree(p)
            removed.append(str(p))
    return removed


def dse_search(pkg: Pkg, pkgs: dict[str, Pkg], *, max_um2: float | None = None,
               min_mhz: float | None = None) -> dict | None:
    """基于线性面积与频率表在预算约束内搜索最优配置片段。"""
    from xirang.core.matrix import points
    from xirang.core.resolve import resolve

    best = None
    for lbl, vals, *_ in points(pkg):
        res = resolve(pkg.name, [pkg.root.parent], cli=vals)
        if max_um2 is not None and res.area_um2 > max_um2:
            continue
        fmax = None
        for row in ((pkg.ip.get("area") or {}).get("measured") or []):
            if row.get("fmax_mhz") is not None:
                fmax = float(row["fmax_mhz"])
                break
        if min_mhz is not None and fmax is not None and fmax < min_mhz:
            continue
        cand = {"label": lbl, "area_um2": round(res.area_um2, 2),
                "knobs": {k: v for k, v in vals.items()}}
        if best is None or cand["area_um2"] > best["area_um2"]:
            best = cand
    return best


def reverse_tree(target_pkg: str, pkgs: dict[str, Pkg]) -> list[str]:
    """包级反向依赖溯源：返回直接或间接引用 target_pkg 的全部包名。"""
    rev: dict[str, set[str]] = {}
    for name, pkg in pkgs.items():
        for dep in (pkg.ip.get("deps") or {}):
            rev.setdefault(dep, set()).add(name)
        for inst in (pkg.ip.get("instances") or []):
            if isinstance(inst, dict) and inst.get("of"):
                rev.setdefault(inst["of"], set()).add(name)
    seen: list[str] = []
    stack = sorted(rev.get(target_pkg, ()))
    while stack:
        cur = stack.pop(0)
        if cur not in seen:
            seen.append(cur)
            stack.extend(sorted(rev.get(cur, ())))
    return seen


LAYER_RANK: dict[str, int] = {
    "L0a": -1, "L0b": 0, "L1": 1, "L2": 2, "L3a": 3, "L3b": 4, "L4": 5, "L5": 6, "L6": 7,
}


def audit_org_dag(pkgs: dict[str, Pkg]) -> list[dict]:
    """跨仓拓扑与纯净度门禁：校验无环、无同层/逆层边、target 隔离、DIP/TECH 纯净度与同名遮蔽。"""
    findings: list[dict] = []
    edges: dict[str, list[str]] = {}
    for name, pkg in sorted(pkgs.items()):
        deps = list((pkg.ip.get("deps") or {}).keys())
        edges[name] = deps

        for msg in check_dip_purity(pkg):
            findings.append({"code": "XR-DIP-001", "level": "error", "pkg": name, "message": msg})
        for msg in check_tech_purity(pkg):
            findings.append({"code": "XR-TECH-001", "level": "error", "pkg": name, "message": msg})

        # 计算含根包 dev_deps 的依赖闭包，检查同名 BSV/BH 遮蔽
        closure: dict[str, Pkg] = {}
        todo = list(deps) + list((pkg.ip.get("dev_deps") or {}).keys())
        while todo:
            cur = todo.pop()
            if cur in closure or cur not in pkgs:
                continue
            closure[cur] = pkgs[cur]
            todo.extend((pkgs[cur].ip.get("deps") or {}).keys())
        for msg in check_bsv_shadowing(pkg, closure):
            findings.append({"code": "XR-PKG-001", "level": "error", "pkg": name, "message": msg})

        for dep in deps:
            dep_pkg = pkgs.get(dep)
            if dep_pkg is None:
                continue
            if pkg.is_target and dep != "xrabi":
                findings.append({
                    "code": "XR-TECH-001", "level": "error", "pkg": name,
                    "message": f"{name} (target) 只能依赖 xrabi，禁止依赖 {dep}",
                })
            elif not pkg.is_target and dep_pkg.is_target:
                findings.append({
                    "code": "XR-TECH-001", "level": "error", "pkg": name,
                    "message": f"{name} 非 target 包禁止反向依赖目标包 {dep}",
                })
            l_a, l_b = pkg.layer, dep_pkg.layer
            if l_a in LAYER_RANK and l_b in LAYER_RANK and LAYER_RANK[l_b] >= LAYER_RANK[l_a]:
                findings.append({
                    "code": "XR-WS-001", "level": "error", "pkg": name,
                    "message": f"层级违例：{name}({l_a}) -> {dep}({l_b})",
                })

    state: dict[str, int] = {}

    def _dfs(u: str) -> None:
        state[u] = 1
        for v in edges.get(u, ()):
            if v not in pkgs:
                continue
            if state.get(v) == 1:
                findings.append({
                    "code": "XR-WS-001", "level": "error", "pkg": u,
                    "message": f"跨仓依赖存在环路：{u} -> {v}",
                })
            elif state.get(v, 0) == 0:
                _dfs(v)
        state[u] = 2

    for n in sorted(pkgs):
        if state.get(n, 0) == 0:
            _dfs(n)
    return findings
