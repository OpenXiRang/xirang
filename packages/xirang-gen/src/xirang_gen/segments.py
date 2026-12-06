"""片上总线分段与跨段链接校验（S5 segments / links）。

段组成以主总线为根的树；每个段可以拥有独立的协议、数据位宽与时钟域。
跨段链接必须显式标明桥接、位宽转换或时钟域同步，否则当场报诊断码：
- `XR-CONV-001`: 两段协议不同而未声明 `bridge`
- `XR-CONV-002`: 两段数据/地址位宽不同而未声明 `width` 转换
- `XR-CONV-003`: 突发或原子性被降级而未声明 `downgrade`
- `XR-CDC-001`: 两段时钟域不同而未声明 `cdc: true`
"""
import dataclasses

from xirang_core.manifest import Bad, Pkg
from xirang_core.model import Resolved


@dataclasses.dataclass(frozen=True)
class SegmentPlan:
    segments: dict[str, dict]
    links: list[dict]


def validate_segments(pkg: Pkg, res: Resolved, pkgs: dict[str, Pkg] | None = None) -> SegmentPlan:
    """校验装配里的 `segments:` 与 `links:`，返回结构化的段与链接表。"""
    raw_segs = pkg.ip.get("segments") or {}
    raw_links = pkg.ip.get("links") or []
    if not raw_segs and not raw_links:
        return SegmentPlan(segments={}, links=[])

    root_ctrl = (pkg.ip.get("contract") or {}).get("ctrl") or {}
    default_bus = res.bus
    default_aw = root_ctrl.get("aw", 32)
    default_dw = root_ctrl.get("dw", 32)
    inst_names = {i.name for i in res.instances}

    norm: dict[str, dict] = {}
    for name, spec in raw_segs.items():
        parent = spec.get("parent")
        if parent is not None and parent not in raw_segs:
            raise Bad(f"{pkg.name}: segments.{name}.parent 指向不存在的段 {parent}")
        for iname in spec.get("instances") or []:
            if iname not in inst_names:
                raise Bad(f"{pkg.name}: segments.{name} 引用了未解析的实例 {iname}")
        norm[name] = {
            "name": name,
            "bus": spec.get("bus", default_bus),
            "clock": spec.get("clock", "clk"),
            "aw": spec.get("aw", default_aw),
            "dw": spec.get("dw", default_dw),
            "parent": parent,
            "timeout": spec.get("timeout"),
            "instances": list(spec.get("instances") or []),
        }

    # 拓扑无环检查
    for name in norm:
        seen = set()
        cur = name
        while cur is not None:
            if cur in seen:
                raise Bad(f"{pkg.name}: segments 的 parent 关系成环（涉及 {cur}）")
            seen.add(cur)
            cur = norm[cur]["parent"]

    links_out: list[dict] = []
    for idx, lnk in enumerate(raw_links):
        src = lnk["from"]
        dst = lnk["to"]
        if src not in norm:
            raise Bad(f"{pkg.name}: links[{idx}].from 指向不存在的段 {src}")
        if dst not in norm:
            raise Bad(f"{pkg.name}: links[{idx}].to 指向不存在的段 {dst}")
        s0, s1 = norm[src], norm[dst]
        if s0["bus"] != s1["bus"] and not lnk.get("bridge"):
            raise Bad(f"XR-CONV-001 {pkg.name}: links[{idx}] 从 {src}({s0['bus']}) "
                      f"到 {dst}({s1['bus']}) 协议不同，需声明 bridge")
        if (s0["dw"] != s1["dw"] or s0["aw"] != s1["aw"]) and not lnk.get("width"):
            raise Bad(f"XR-CONV-002 {pkg.name}: links[{idx}] 从 {src}({s0['aw']}/{s0['dw']}) "
                      f"到 {dst}({s1['aw']}/{s1['dw']}) 位宽不同，需声明 width")
        if s0["clock"] != s1["clock"] and not lnk.get("cdc"):
            raise Bad(f"XR-CDC-001 {pkg.name}: links[{idx}] 从 {src}({s0['clock']}) "
                      f"到 {dst}({s1['clock']}) 时钟域不同，需声明 cdc: true")
        if lnk.get("kind") == "mem" and s1["bus"] in ("apb4", "axi4-lite", "wishbone", "tl-ul") and not lnk.get("downgrade"):
            raise Bad(f"XR-CONV-003 {pkg.name}: links[{idx}] 突发存储口接到无突发总线 {s1['bus']}，需声明 downgrade: true")
        links_out.append({
            "from": src, "to": dst,
            "kind": lnk.get("kind", "bus"),
            "cdc": bool(lnk.get("cdc", False)),
            "bridge": lnk.get("bridge"),
            "width": lnk.get("width"),
            "downgrade": bool(lnk.get("downgrade", False)),
            "timeout": lnk.get("timeout"),
            "desc": lnk.get("desc", ""),
        })

    return SegmentPlan(segments=norm, links=links_out)
