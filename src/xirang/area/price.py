"""价目表：实测过的配置直接查表，没测过的按「基线 + 每参数 + 每特性」叠加。

叠加不是白来的。gpio 全网格（6 个合法组合 × 4 个位宽）实测下来，特性之间会
互相借用逻辑：irq+bidir 在 8 针处比两项相加**多** 9.57%，在 32 针处又少 4.68%，
符号两边都有。所以叠加的结果要按实测的最差欠估抬一道余量，才谈得上「恒为高估」。
落在实测网格上的配置不走这条路——直接给实测值，既精确又不必抬。

装配那一层的承诺不同，见 annotate。
"""
from xirang.core.manifest import Bad, Pkg, load
from xirang.core.model import Instance, Resolved
from xirang.core.resolve import resolve_pkg


def _interp(points: dict, x: float, delta: bool = False) -> float:
    """按实测点插值。落在点之间就线性插，落在两端之外的规矩见下。

    存点而不是拟直线，是因为参数曲线可能有结构断点——uart 的 FIFO 在深度 3 以上
    换了实现，一条直线怎么拟都会把中间低估。

    格点之外，两种曲线的规矩不同。绝对量的曲线有真实趋势，沿最近一段外推是对的，
    但不许推到比那一侧最近的实测点还低。增量曲线（特性与参数的代价）在大规模上被
    综合噪声主导，下降的尾巴不是趋势：`sram` 的 `sync` 四点量下来 1,030.96、
    1,249.64、1,866.76、282.80，沿最后一段外推到 1024 字得 −2,885.12，一个要花钱的
    特性成了省钱的，上界承诺当场作废。所以增量曲线出了格点一律取整条曲线的最大值。
    """
    xs = sorted(float(k) for k in points)
    ys = [float(points[k]) for k in sorted(points, key=lambda k: float(k))]
    if len(xs) == 1:
        return ys[0]
    out = x < xs[0] or x > xs[-1]
    if out and delta:
        return max(ys)
    if x <= xs[0]:
        lo, hi = 0, 1
    elif x >= xs[-1]:
        lo, hi = len(xs) - 2, len(xs) - 1
    else:
        hi = next(i for i, v in enumerate(xs) if v >= x)
        lo = hi - 1
    if xs[hi] == xs[lo]:
        return ys[lo]
    frac = (x - xs[lo]) / (xs[hi] - xs[lo])
    y = ys[lo] + frac * (ys[hi] - ys[lo])
    if out:
        y = max(y, ys[0] if x < xs[0] else ys[-1])
    return y


def _term(spec: dict, vals, delta: bool = False) -> float:
    """一条价目折算成面积。两种形态：

      {fixed, per, k}   仿射，用于特性叠加
      {points, per}     实测点插值，用于有结构断点的参数曲线
    """
    if not spec:
        return 0.0
    per = spec.get("per")
    if "points" in spec:
        if not per:
            raise Bad("points 形态必须给 per，指明这条曲线沿哪个旋钮")
        if per not in vals:
            raise Bad(f"价目表引用了不存在的旋钮 {per}")
        a = _interp(spec["points"], float(vals[per].value), delta)
        # 凹曲线的弦在曲线之下，点间插值系统性偏低（uart 实测最多低 3.54%）。
        # 按实测残差加一个余量，让「恒为高估」由构造保证，而不是碰运气。
        return a * (1.0 + float(spec.get("margin", 0.0)))
    a = float(spec.get("fixed", 0.0))
    k = float(spec.get("k", 0.0))
    if per:
        if per not in vals:
            raise Bad(f"价目表引用了不存在的旋钮 {per}")
        a += k * float(vals[per].value)
    return a


def measured(pkg: Pkg, vals, *, area_doc: dict | None = None, metric: str = "um2") -> float | None:
    """这套旋钮实测过吗。实测过就不必再猜，也不必抬余量。

    每一行必须把旋钮写全。少写一个，那一行就把「那个旋钮取任意值」都认成
    自己量过的点——plic 原来只写 sources，于是 16 个上下文的配置也被当成
    2 个上下文那次实测，直接返回一个小了五倍的数，还不抬余量。
    """
    knobs = set(pkg.ip.get("params") or {}) | set(pkg.ip.get("features") or {})
    area = area_doc if area_doc is not None else (pkg.ip.get("area") or {})
    for row in area.get("measured", []) or []:
        if metric not in row:
            continue
        at = row.get("at") or {}
        miss = sorted(knobs - set(at))
        if miss:
            raise Bad(f"{pkg.name} 的实测点 {at} 没写全旋钮 {miss}——"
                      f"少写一个就等于声称那个旋钮取什么值都是这个面积")
        if all(k in vals and vals[k].value == v for k, v in at.items()):
            return float(row[metric])
    return None


def _price_from_doc(pkg: Pkg, area: dict, vals, *, lift: bool = True,
                    metric: str = "um2", use_measured: bool = True) -> tuple[float, dict[str, float]]:
    """共用标定预测引擎：同时服务 ASIC 与 FPGA 多目标指标及留一法证伪。"""
    per_knob: dict[str, float] = {}
    if use_measured:
        hit = measured(pkg, vals, area_doc=area, metric=metric)
        if hit is not None:
            return hit, per_knob
    if not area.get("base") and not pkg.is_assembly and not pkg.is_library and not pkg.is_target:
        raise Bad(f"{pkg.name} 没有价目表，面积算不出来——"
                  f"先跑一次 xirang build --neutral 把它量出来")
    base_spec = area.get("base")
    total = float(base_spec) if isinstance(base_spec, (int, float)) else _term(base_spec, vals)

    for pn, spec in (area.get("params") or {}).items():
        if pn not in vals:
            raise Bad(f"价目表引用了不存在的旋钮 {pn}")
        pts = spec.get("points")
        if not pts:
            raise Bad(f"{pkg.name} 的 params.{pn} 得给一条 points 曲线")
        gate = spec.get("when")
        if gate is not None:
            if gate not in (pkg.ip.get("features") or {}):
                raise Bad(f"{pkg.name} 的 params.{pn}.when 挂了不存在的特性 {gate}")
            if not vals[gate].value:
                per_knob[pn] = 0.0
                continue
        dflt = ((pkg.ip.get("params") or {}).get(pn) or {}).get("default")
        if dflt is not None and abs(_interp(pts, float(dflt), True)) > 1e-6:
            raise Bad(f"{pkg.name} 的 params.{pn} 是增量曲线，"
                      f"默认值 {dflt} 处必须为 0，否则基线被算两次")
        cost = _interp(pts, float(vals[pn].value), True)
        per_knob[pn] = cost
        total += cost

    feat_area_map = area.get("features") or {}
    for fn, f in (pkg.ip.get("features") or {}).items():
        v = vals[fn].value
        spec = feat_area_map.get(fn) if fn in feat_area_map else f.get("area")
        if not spec:
            continue
        if f.get("type", "bool") == "choice":
            cost = _term(spec.get(v), vals, True) if isinstance(spec, dict) else 0.0
        else:
            cost = _term(spec, vals, True) if v else 0.0
        per_knob[fn] = cost
        total += cost

    m = float(area.get("margin", 0.0))
    if lift and m:
        total *= (1.0 + m)
    return total, per_knob


def price(pkg: Pkg, vals, lift: bool = True) -> tuple[float, dict[str, float]]:
    """返回 (总面积, 每个旋钮各摊多少)。后者是面板第五问的答案。"""
    return _price_from_doc(pkg, pkg.ip.get("area") or {}, vals, lift=lift)


def load_target_price(pkg: Pkg, target: str | None = None) -> dict:
    """按 B8 PriceABI 查找目标标定包 price/<target>.yaml（不回退内嵌 area）。"""
    tgt = target or pkg.ip.get("target")
    if tgt:
        tf = pkg.root / "price" / f"{tgt}.yaml"
        if tf.is_file():
            return dict(load(tf))
    p = pkg.ip.get("price")
    if isinstance(p, str) and (pkg.root / p).is_file():
        return dict(load(pkg.root / p))
    if isinstance(p, dict):
        return dict(p)
    return {}


def price_target(pkg: Pkg, vals, *, target: str | None = None, lift: bool = True) -> dict:
    """计算 ASIC (um2) 或 FPGA (lut/ff/bram/dsp) 解耦目标成本向量。"""
    doc = load_target_price(pkg, target)
    tgt = str(target or doc.get("target") or pkg.ip.get("target") or "default")
    if not doc:
        raise Bad(f"{pkg.name} 找不到目标 {tgt} 的 B8 PriceABI 标定表")
    if isinstance(sub := doc.get("metrics"), dict) and sub:
        out_metrics: dict[str, float] = {}
        per: dict[str, dict[str, float]] = {}
        for mname, mdoc in sub.items():
            val, pk = _price_from_doc(
                pkg, mdoc, vals, lift=lift, metric=mname, use_measured=True)
            out_metrics[mname] = val
            per[mname] = pk
        return {"target": tgt, "metrics": out_metrics, "per_knob": per}
    metric = str(doc.get("metric") or "um2")
    val, pk = _price_from_doc(pkg, doc, vals, lift=lift, metric=metric, use_measured=True)
    return {"target": tgt, "metric": metric, metric: val,
            "metrics": {metric: val}, "per_knob": pk}


def leave_one_out_falsify(pkg: Pkg, area_doc: dict | None = None,
                          *, target: str | None = None) -> list[str]:
    """B8 PriceABI 留一法交叉证伪：检验所有实测行是否被模型上界安全包络。"""
    area = area_doc if area_doc is not None else load_target_price(pkg, target)
    if not area:
        return []
    err_spec = area.get("error") or {}
    if err_spec.get("sign") not in (None, "over"):
        return []
    rows = area.get("measured") or []
    if not rows or not area.get("base"):
        return []
    metric = str(area.get("metric") or ("lut" if "lut" in rows[0] else "um2"))
    worst_def = 0.0
    bad_rows: list[str] = []
    for row in rows:
        if metric not in row:
            continue
        actual = float(row[metric])
        if actual <= 0:
            continue
        at = dict(row.get("at") or {})
        vals = resolve_pkg(pkg, {}, f"{pkg.path} (loo)", None, at)
        pred, _ = _price_from_doc(
            pkg, area, vals, lift=True, metric=metric, use_measured=False)
        if pred + 1e-6 < actual:
            deficit = (actual - pred) / actual
            worst_def = max(worst_def, deficit)
            bad_rows.append(f"{at}: 预测 {pred:,.2f} < 实测 {actual:,.2f}")
    if not bad_rows:
        return []
    cur_m = float(area.get("margin", 0.0))
    need_m = (1.0 + cur_m) / max(1e-9, 1.0 - worst_def) - 1.0
    return [f"XR-PRICE-001 {pkg.name} 留一法证伪失败（误差 sign=over 被击穿，需 margin >= {need_m:.3f}）："
            + "；".join(bad_rows)]


# 装配层的偏差口径：由上面三个实测点定，留一点余头。超出就是模型该重看了。
ASM_BAND = 0.20


def _workspace_target_entry(pkg: Pkg, pkgs: dict[str, Pkg],
                            target: str | None = None) -> dict:
    """从工作区中 kind: target 包的 price/<target>.yaml 读取该 IP 的标定条目。"""
    for tpkg in sorted(pkgs.values(), key=lambda p: p.name):
        if not tpkg.is_target:
            continue
        if target and tpkg.name != target:
            continue
        tf = tpkg.root / "price" / f"{tpkg.name}.yaml"
        if not tf.is_file():
            continue
        doc = dict(load(tf))
        entries = doc.get("entries") or {}
        if pkg.name in entries and isinstance(entries[pkg.name], dict):
            merged = {
                k: v for k, v in doc.items()
                if k in ("target", "unit", "metric", "margin", "error", "corner")
            }
            merged.update(entries[pkg.name])
            return merged
    return {}


def annotate(res: Resolved, pkgs: dict[str, Pkg], lenient: bool = False) -> Resolved:
    """把面积填进每个实例，并逐层累加。

    `lenient` 给只是要看一眼的命令用（`inspect`、`tree`）：没有价目表的包记进
    `res.unpriced`，面积留零**而且看得见**，不把整条命令挡掉。诊断闸门里
    XR-AREA-006 本来就是 info——它不该挡仿真，也不该挡「打印出来看看」。
    报总数的地方仍然照旧抛错：那里缺一块就是在骗人。
    """
    def rec(insts: list[Instance]) -> float:
        s = 0.0
        for i in insts:
            ip_pkg = pkgs[i.of]
            try:
                if (ip_pkg.ip.get("area") or {}).get("base") or ip_pkg.ip.get("price"):
                    own, per_knob = price(ip_pkg, i.values, lift=False)
                else:
                    tdoc = _workspace_target_entry(ip_pkg, pkgs)
                    if tdoc.get("base"):
                        metric = str(tdoc.get("metric") or "um2")
                        own, per_knob = _price_from_doc(
                            ip_pkg, tdoc, i.values, lift=False, metric=metric, use_measured=True)
                    else:
                        own, per_knob = price(ip_pkg, i.values, lift=False)
            except Bad:
                if not lenient:
                    raise
                res.unpriced.append(i.of)
                own, per_knob = 0.0, {}
            for k, c in per_knob.items():
                i.values[k].area_um2 = c
            i.area_um2 = own + rec(i.children)
            s += i.area_um2
        return s

    root = pkgs.get(res.top)
    used = closure(root, pkgs)
    # 顶层自己的面积只有装配才另算。叶子做顶层时它就是那唯一的实例，
    # 上面的 rec 已经按真实旋钮算过了；这里再算一次既重复计价，
    # 又因为拿的是空旋钮表而直接报「价目表引用了不存在的旋钮」。
    own = (price(root, {})[0]
           if root and root.is_assembly and (root.ip.get("area") or {}).get("base")
           else 0.0)
    # 库里的模块整颗芯片只例化一次（总线绑定器、交换网），所以按包记一次。
    # 只算这颗芯片依赖到的：从前把搜索路径上所有库包都加进来，一颗 uart 也背着三万多
    for n, p in pkgs.items():
        if n != res.top and n in used and p.is_library:
            if (p.ip.get("area") or {}).get("base"):
                own += price(p, {})[0]
            else:
                tdoc = _workspace_target_entry(p, pkgs)
                if tdoc.get("base"):
                    metric = str(tdoc.get("metric") or "um2")
                    own += _price_from_doc(p, tdoc, {}, lift=True, metric=metric)[0]
    # 装配不是各实例之和：综合会跨边界优化，独立综合时保住的端口在装配里被并掉，
    # 而嵌套的握手又比独立边界贵。实测这个系数在 0.94 到 1.29 之间，取中。
    #
    # 三个装配实测下来，预测都偏保守，幅度 13.59% / 14.53% / 18.51%
    # （soc-mcu 无核那版 / soc-linux 128 字 / soc-mcu 有核 256 字）。
    # 所以口径是「偏保守，但不超过 ASM_BAND」——两侧都查，见 cli 的 build。
    # 叶子的价目表仍是上界，装配这一层只是估计——两件事的承诺不同。
    fac = 1.0
    for n, p in pkgs.items():
        if n in used and p.is_library:
            fac = max(fac, ((p.ip.get("area") or {}).get("assembly") or {})
                      .get("factor", 1.0))
    res.area_um2 = own + rec(res.instances) * fac
    return res


def closure(top: Pkg | None, pkgs: dict[str, Pkg]) -> set[str]:
    """顶层经依赖与例化走得到的包名。"""
    if top is None:
        return set()
    from xirang.core.lock import resolve_deps
    return set(resolve_deps(top, pkgs))


def gen_parts(pkg: Pkg) -> list[tuple[str, str]]:
    """摘要的组成部分，带名字。**顺序与内容必须与从前一致**，否则全库价目表一起失效。

    拆开是为了失效时说得出「哪里变了」：生成器改了还是这个包自己的源码改了，
    两者的处置完全不同——前者重测即可，后者要先看设计。
    """
    from xirang.core.resolve import resolve_pkg
    from xirang.gen.regmap import bsv
    from xirang.gen.wrap import flat_emit, wrap

    # 没有寄存器图的 IP 也要有摘要。原来一见 regmap 为空就返回 None，
    # 于是 sram 这种纯手写的 IP 完全没有失效检测——改了实现，价目表照旧。
    out: list[tuple[str, str]] = []
    if pkg.regmap:
        out.append(("生成:寄存器组", bsv(pkg)))
        # 包装层也是生成的，也进面积。只取默认配置那一份即可——
        # 生成器一变，这一份就跟着变。
        if flat_emit(pkg) is not None:
            out.append(("生成:包装层", wrap(pkg, resolve_pkg(pkg, {}, "digest", None, {}))))
    # 手写的源码也要进摘要。只看生成物的话，改了 IP 自己的逻辑（uart 的取数、
    # spi 的采样、timer 的比较）面积明明变了却没人报警——那正是这套机制
    # 当初要防的「悄悄失效」。
    for src in pkg.dirs("hwsrc"):
        if not src.is_dir():
            continue
        for f in sorted(list(src.rglob("*.bsv")) + list(src.rglob("*.bs"))):
            out.append((f"源码:{f.relative_to(pkg.root)}", f.read_text(encoding="utf-8")))
    return out


def part_digests(pkg: Pkg) -> dict[str, str]:
    import hashlib
    return {k: hashlib.sha256(t.encode()).hexdigest()[:12] for k, t in gen_parts(pkg)}


def diffsigs(pkg: Pkg, rev: str = "HEAD") -> tuple[list[tuple[str, str, str]], str]:
    """摘要失效时说清哪里变了，而不只是说失效了。

    生成的那几部分与源码分开报。源码逐个与 `rev` 比字节：**一个都没动而摘要又对不上，
    那差异只可能来自生成器**——那是改了息壤、全库价目表一起失效的那种情形，重测即可，
    不必去看设计。
    """
    import subprocess

    now = part_digests(pkg)
    rows, moved = [], []
    for label, cur in now.items():
        if not label.startswith("源码:"):
            rows.append((label, cur, "生成物"))
            continue
        rel = label.removeprefix("源码:")
        r = subprocess.run(["git", "-C", str(pkg.root), "show", f"{rev}:{rel}"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            rows.append((label, cur, f"{rev} 里没有这个文件"))
            moved.append(label)
            continue
        old = (pkg.root / rel).read_text(encoding="utf-8")
        same = r.stdout == old
        rows.append((label, cur, "未改" if same else f"与 {rev} 不同"))
        if not same:
            moved.append(label)
    c = (pkg.ip.get("area") or {}).get("corner") or {}
    stale_now = c.get("gen_digest") not in (None, gen_digest(pkg))
    if not stale_now:
        note = "价目表没失效"
    elif moved:
        note = f"源码动了（{len(moved)} 个文件），面积失效是应该的——先看设计再重测"
    else:
        note = "源码一个字节都没动，差异只能来自生成器：重测即可"
    return rows, note


def gen_digest(pkg: Pkg) -> str | None:
    """当前生成器会为这个包吐出什么——对产物取摘要。

    手工维护版本号两头不讨好：忘了升是漏报，升了没改输出是误报（0.4 只加了
    一条校验，输出与 0.3 逐字节相同，却报了过期）。对**产物**取摘要，两种错都没有。
    """
    import hashlib

    parts = [t for _, t in gen_parts(pkg)]
    if not parts:
        return None
    return "sha256:" + hashlib.sha256("".join(parts).encode()).hexdigest()[:16]


def stale(pkg: Pkg) -> str | None:
    """价目表是不是对着另一份生成产物量的。是的话它已经悄悄失效了。

    没有价目表不归这里管：那是 XR-AREA-006，面积未知，只报不挡。
    """
    if not pkg.ip.get("area"):
        return None
    c = pkg.ip["area"].get("corner") or {}
    now = gen_digest(pkg)
    if now is None:
        return None       # 既没有寄存器图也没有源码，没什么可摘要的
    got = c.get("gen_digest")
    if got is None:
        return f"{pkg.name} 的价目表没记生成产物摘要，无法判断是否失效"
    if str(got) != now:
        return (f"{pkg.name} 的价目表是对着另一份生成产物量的（记的 {got}，"
                f"现在 {now}）——生成的逻辑变了，面积已失效，重测再用")
    return None


def _shape(spec) -> str:
    return "points" if spec and "points" in spec else "affine"


def model_note(pkg: Pkg) -> str:
    a = pkg.ip.get("area") or {}
    e = a.get("error") or {}
    c = a.get("corner") or {}
    if not a:
        return "无价目表"
    gen = c.get("gen_digest", "?")
    return (f"{a.get('model', '?')}/{_shape(a.get('base'))}，生成器 {gen}，"
            f"误差界 {e.get('bound', '?')}"
            f"（{'恒为高估' if e.get('sign') == 'over' else e.get('sign', '?')}），"
            f"口径 {c.get('tool', '?')}/{c.get('pdk', '?')}@{c.get('freq_mhz', '?')}MHz"
            f" 测于 {c.get('measured', '?')}")
