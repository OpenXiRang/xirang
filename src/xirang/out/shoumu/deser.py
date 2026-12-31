"""Bidirectional deserializers converting xirang Ctx, CMSIS-SVD, YAML, and JSON into SocModel."""
from __future__ import annotations

import xml.etree.ElementTree as ET
import yaml

from xirang.out.chip import devices
from xirang.out.dts import _irq_map
from xirang.out.regview import read
from xirang.out.target import Ctx

from .ir import DeviceModel, FieldModel, IrqModel, MemRegionModel, RegModel, SocModel

_SVD_ACC_REV = {
    "read-write": "rw",
    "read-only": "r",
    "write-only": "w",
    "read-writeonce": "rw",
    "read-writeOnce": "rw",
    "writeonce": "w",
}


def _int(val: str | int | None, default: int = 0) -> int:
    if val is None:
        return default
    if isinstance(val, int):
        return val
    s = val.strip().lower()
    if not s:
        return default
    return int(s, 0)


def from_xirang_ctx(ctx: Ctx) -> SocModel:
    """Build a canonical SocModel by flattening L5 xirang resolution context."""
    top = ctx.pkgs[ctx.res.top]
    ident = top.ip.get("identity") or {}
    plic, routes = _irq_map(ctx)
    irq_by_dev: dict[str, list[IrqModel]] = {}
    for route in routes:
        # route tuples may be (irq_id, dev_name, ...) or similar; normalize defensively
        if isinstance(route, tuple) and len(route) >= 2:
            irq_id, src = route[0], str(route[1])
            dev_key = src.split(".")[0]
            irq_by_dev.setdefault(dev_key, []).append(
                IrqModel(name=src.replace(".", "_"), irq_id=int(irq_id))
            )

    dev_models: list[DeviceModel] = []
    mem_models: list[MemRegionModel] = []
    for d in devices(ctx):
        if d.addr is None:
            continue
        if d.of in ("rom", "sram", "sdram", "ddrc", "qmem"):
            kind = "rom" if d.of == "rom" else "ram"
            mem_models.append(MemRegionModel(name=d.name, base=int(d.addr), size=int(d.size or 0x10000), kind=kind))
        regs_raw, head = read(d.pkg, d.knobs)
        reg_models: list[RegModel] = []
        for r in regs_raw or ():
            fields = tuple(
                FieldModel(
                    name=str(f["name"]),
                    lo=int(f["lo"]),
                    width=int(f["w"]),
                    access=str(f.get("sw") or "rw"),
                    reset=int(f.get("reset") or 0),
                    desc=str(f.get("desc") or ""),
                    woclr=bool(f.get("woclr")),
                    onread=str(f.get("onread") or ""),
                )
                for f in r.fields
            )
            reset = sum((f.reset << f.lo) for f in fields)
            acc_set = {f.access for f in fields}
            acc = next(iter(acc_set)) if len(acc_set) == 1 else "rw"
            reg_models.append(
                RegModel(
                    name=str(r.name),
                    offset=int(r.offset),
                    width=int(r.width),
                    access=acc,
                    reset=reset,
                    desc=str(r.desc or ""),
                    fields=fields,
                )
            )
        if not reg_models and d.of not in ("rom", "sram", "sdram", "ddrc", "qmem"):
            # Keep peripheral in address map even if it has no explicit regmap
            pass
        dev_models.append(
            DeviceModel(
                name=d.name,
                kind=d.of,
                base_addr=int(d.addr),
                size=int((head.get("size") if head else None) or d.size or 0x1000),
                desc=str((d.pkg.ip.get("identity") or {}).get("summary") or d.of),
                regs=tuple(reg_models),
                irqs=tuple(irq_by_dev.get(d.name, ())),
            )
        )

    return SocModel(
        name=str(ctx.res.top),
        version=str(top.ip.get("version", "0.1.0")),
        bus=str(ctx.res.bus or "axi4lite"),
        irq_controller=str(plic or "plic"),
        desc=str(ident.get("summary") or ctx.res.top),
        devices=tuple(dev_models),
        memories=tuple(mem_models),
    )


def from_cmsis_svd(xml_text: str) -> SocModel:
    """Deserialize CMSIS-SVD 1.3 XML into a canonical SocModel."""
    root = ET.fromstring(xml_text)
    name = (root.findtext("name") or "soc").strip()
    version = (root.findtext("version") or "0.1.0").strip()
    desc = (root.findtext("description") or name).strip()

    periphs: dict[str, DeviceModel] = {}
    for pel in root.findall("./peripherals/peripheral"):
        pname = (pel.findtext("name") or "periph").strip()
        derived = pel.attrib.get("derivedFrom")
        base_addr = _int(pel.findtext("baseAddress"), 0)
        size = _int(pel.findtext("./addressBlock/size"), 0x1000)
        kind = (pel.findtext("groupName") or pname).strip().lower()
        pdesc = (pel.findtext("description") or kind).strip()

        irqs = tuple(
            IrqModel(
                name=(iel.findtext("name") or f"{pname}_irq").strip(),
                irq_id=_int(iel.findtext("value"), 0),
                desc=(iel.findtext("description") or "").strip(),
            )
            for iel in pel.findall("interrupt")
        )

        regs: list[RegModel] = []
        for rel in pel.findall("./registers/register"):
            rname = (rel.findtext("name") or "REG").strip()
            offset = _int(rel.findtext("addressOffset"), 0)
            width = _int(rel.findtext("size"), 32)
            racc = _SVD_ACC_REV.get((rel.findtext("access") or "read-write").strip(), "rw")
            rreset = _int(rel.findtext("resetValue"), 0)
            rdesc = (rel.findtext("description") or "").strip()
            fields: list[FieldModel] = []
            for fel in rel.findall("./fields/field"):
                fname = (fel.findtext("name") or "VAL").strip()
                lo = _int(fel.findtext("bitOffset"), 0)
                fw = _int(fel.findtext("bitWidth"), 1)
                facc = _SVD_ACC_REV.get((fel.findtext("access") or "read-write").strip(), racc)
                woclr = (fel.findtext("modifiedWriteValues") or "").strip() == "oneToClear"
                onread_raw = (fel.findtext("readAction") or "").strip()
                onread = {"clear": "rclr", "set": "rset"}.get(onread_raw, "")
                freset = (rreset >> lo) & ((1 << fw) - 1)
                fields.append(
                    FieldModel(
                        name=fname,
                        lo=lo,
                        width=fw,
                        access=facc,
                        reset=freset,
                        desc=(fel.findtext("description") or "").strip(),
                        woclr=woclr,
                        onread=onread,
                    )
                )
            regs.append(
                RegModel(
                    name=rname,
                    offset=offset,
                    width=width,
                    access=racc,
                    reset=rreset,
                    desc=rdesc,
                    fields=tuple(fields),
                )
            )
        if not regs and derived and derived in periphs:
            regs = list(periphs[derived].regs)

        periphs[pname] = DeviceModel(
            name=pname.lower(),
            kind=kind,
            base_addr=base_addr,
            size=size,
            desc=pdesc,
            regs=tuple(regs),
            irqs=irqs,
        )

    return SocModel(name=name.lower(), version=version, desc=desc, devices=tuple(periphs.values()))


def from_regmap_yaml(yaml_text: str, *, name: str = "soc", base_addr: int = 0) -> SocModel:
    """Deserialize an OpenXiRang regmap/ip YAML description into SocModel."""
    data = yaml.safe_load(yaml_text) or {}
    if isinstance(data, dict) and "devices" in data and "name" in data:
        return SocModel.from_dict(data)

    regs_raw = data.get("regs") or data.get("registers") or []
    reg_models: list[RegModel] = []
    for r in regs_raw:
        fields = tuple(
            FieldModel(
                name=str(f.get("name", "val")),
                lo=int(f.get("lo", 0)),
                width=int(f.get("w", f.get("width", 1))),
                access=str(f.get("sw", f.get("access", "rw"))),
                reset=int(f.get("reset", 0)),
                desc=str(f.get("desc", "")),
            )
            for f in (r.get("fields") or ())
        )
        reg_models.append(
            RegModel(
                name=str(r["name"]),
                offset=_int(r.get("offset", 0)),
                width=int(r.get("width", 32)),
                access=str(r.get("sw", r.get("access", "rw"))),
                reset=_int(r.get("reset", 0)),
                desc=str(r.get("desc", "")),
                fields=fields,
            )
        )
    dev_name = str(data.get("name") or name)
    return SocModel(
        name=dev_name,
        version=str(data.get("version", "0.1.0")),
        devices=(
            DeviceModel(
                name=dev_name,
                kind=dev_name,
                base_addr=_int(data.get("base_addr"), base_addr),
                size=_int(data.get("size"), 0x1000),
                regs=tuple(reg_models),
            ),
        ),
    )


def from_json(text: str) -> SocModel:
    """Deserialize canonical ShouMu JSON IR into SocModel."""
    return SocModel.from_json(text)
