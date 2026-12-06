"""可再导入的完整配置：模型 <-> YAML。round-trip 判据靠这一对。"""
from xirang_core.model import Resolved


def to_doc(res: Resolved) -> dict:
    def one(i):
        d = {"name": i.name, "of": i.of,
             "with": {k: v.value for k, v in i.values.items()}}
        if i.addr is not None:
            d["addr"] = f"{i.addr:#010x}"
        if i.size is not None:
            d["size"] = f"{i.size:#x}"
        if i.bus:
            d["bus"] = i.bus
        if getattr(i, "space", "mmio") != "mmio":
            d["space"] = i.space
        if getattr(i, "bar", None) is not None:
            d["bar"] = i.bar
        if getattr(i, "bdf", None):
            d["bdf"] = i.bdf
        if getattr(i, "pin_map", None):
            d["pins"] = dict(i.pin_map)
        if getattr(i, "pin_modes", None):
            d["pin_modes"] = list(i.pin_modes)
        if i.children:
            d["instances"] = [one(c) for c in i.children]
        return d
    return {"xirang": 1, "top": res.top, "bus": res.bus,
            "instances": [one(i) for i in res.instances]}


def from_doc(doc, pkgs: dict) -> Resolved:
    """从导出的 resolved 配置重建模型。round-trip 判据靠它。"""
    from xirang_core.model import Candidate, Instance, Value

    def one(d) -> Instance:
        vals = {k: Value(name=k, value=v,
                         winner=Candidate("instance", v, "<resolved>"))
                for k, v in (d.get("with") or {}).items()}
        return Instance(
            name=d["name"], of=d["of"], values=vals,
            addr=int(str(d["addr"]), 0) if d.get("addr") is not None else None,
            size=int(str(d["size"]), 0) if d.get("size") is not None else None,
            bus=d.get("bus"),
            space=d.get("space", "mmio"),
            bar=d.get("bar"),
            bdf=d.get("bdf"),
            pin_map=dict(d.get("pins") or {}),
            pin_modes=list(d.get("pin_modes") or []),
            children=[one(c) for c in d.get("instances", [])],
        )

    res = Resolved(top=doc["top"], bus=doc["bus"],
                   instances=[one(i) for i in doc["instances"]])
    for _, i in res.walk():
        p = pkgs.get(i.of)
        if not (p and p.regmap):
            continue
        shape = ((p.ip.get("contract") or {}).get("ctrl") or {}).get("shape", "flat")
        if shape == "none":
            continue
        if i.addr is None:
            i.addr = int(str(p.regmap.get("base")), 0)
        if i.size is None:
            i.size = int(str(p.regmap.get("size")), 0)
    return res
