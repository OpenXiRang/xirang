"""按解出来的配置看一个包的寄存器。

导出 SystemRDL 与 IP-XACT 都要这一份：**特性关掉的字段按构造不存在**，
参数已经取值，位宽是数字不是旋钮名。
"""
import dataclasses

import yaml
from xirang_gen.regmap import _rows, feat_on


@dataclasses.dataclass(frozen=True)
class Reg:
    name: str
    offset: int
    desc: str
    width: int
    fields: list[dict]
    arr: dict | None = None
    alias: str | None = None


def read(pkg, knobs: dict) -> tuple[list[Reg], dict]:
    """返回（寄存器表, 头部元信息）。没得导就返回空表。"""
    if ((pkg.ip.get("contract") or {}).get("ctrl") or {}).get("shape") == "none":
        return [], {"skip": "shape-none"}
    f = pkg.root / "regmap.yaml"
    if not f.is_file():
        return [], {}
    spec = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    dw = int((spec.get("contract") or {}).get("dw", 32))
    rows = _rows(spec, spec.get("params") or [], dw)

    def on(feat) -> bool:
        if feat is None:
            return True
        if isinstance(feat, tuple):
            return feat_on(feat, knobs.get(feat[0]))
        return bool(knobs.get(feat))

    def width(w) -> int:
        s = str(w)
        return int(s) if s.lstrip("-").isdigit() else int(knobs.get(s, 32))

    out = []
    for r in rows:
        if not on(r.get("feat")):
            continue
        fs = []
        for x in r["fields"]:
            if not on(x.get("feat")):
                continue
            w = width(x["w"])
            lo = int(x["lo"]) if x.get("lo") is not None else 0
            rst = x.get("reset")
            if rst is not None:
                rst = int(rst) & ((1 << w) - 1)
            fs.append({**x, "w": w, "lo": lo, "hi": lo + w - 1, "reset": rst})
        if fs:
            arr = dict(r["arr"]) if r.get("arr") else None
            if arr and str(arr.get("count")) in knobs:
                arr["count"] = int(knobs[str(arr["count"])])
            out.append(Reg(
                name=r["name"], offset=int(r["offset"]),
                desc=r.get("desc") or "", width=int(r.get("rw") or dw),
                fields=fs, arr=arr, alias=r.get("alias"),
            ))
    head = {
        "dw": dw, "aw": int((spec.get("contract") or {}).get("aw", 8)),
        "base": int(str(spec.get("base", 0)), 0),
        "size": int(str(spec.get("size", 0)), 0),
        "mems": list(spec.get("mems") or []),
        "enums": dict(spec.get("enums") or {}),
        "reg_shift": spec.get("reg_shift"),
        "reg_io_width": spec.get("reg_io_width"),
    }
    return out, head
