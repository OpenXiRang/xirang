"""外部标准逆向导入器（SystemRDL 2.0 / IP-XACT / CMSIS-SVD / Verilog Flist）。"""
import pathlib
import re
import xml.etree.ElementTree as ET

from xirang_core import ext


def import_rdl(path: pathlib.Path) -> dict:
    """将 SystemRDL 2.0 文件导入为 regmap.yaml 字典（优先尝试 MIT systemrdl-compiler）。"""
    txt = path.read_text(encoding="utf-8")
    try:
        from systemrdl import RDLCompiler
        rdlc = RDLCompiler()
        rdlc.compile_file(str(path))
        root = rdlc.elaborate()
        regs = []
        for child in root.top.children():
            if child.__class__.__name__ == "RegNode":
                fields = []
                for f in child.fields():
                    fields.append({
                        "name": f.inst_name,
                        "bits": f"{f.msb}:{f.lsb}",
                        "sw": str(f.get_property("sw")).split(".")[-1],
                        "hw": str(f.get_property("hw")).split(".")[-1],
                        **({"reset": int(f.get_property("reset"))} if f.get_property("reset") is not None else {}),
                    })
                regs.append({"name": child.inst_name, "offset": f"{child.address_offset:#x}", "fields": fields})
        return {"ip": root.top.inst_name, "contract": {"aw": 8, "dw": 32}, "base": "0x10000000", "size": "0x100", "regs": regs}
    except Exception:
        pass

    # Fallback lightweight RDL parser for reg/field blocks
    regs = []
    am = re.search(r"addrmap\s+(\w+)\s*\{", txt)
    ip_name = am.group(1) if am else path.stem
    for m in re.finditer(r"reg\s*\{(.*?)\}\s*(\w+)(?:\[(\d+)\])?\s*@\s*(0x[0-9a-fA-F]+|\d+)(?:\s*\+=\s*(0x[0-9a-fA-F]+|\d+))?\s*;", txt, re.S):
        body, rname, cnt, off, stride = m.groups()
        fields = []
        for fm in re.finditer(r"field\s*\{(.*?)\}\s*(\w+)\[(\d+):(\d+)\](?:\s*=\s*(\d+))?\s*;", body, re.S):
            fbody, fname, hi, lo, rst = fm.groups()
            sw_m = re.search(r"sw\s*=\s*(\w+)", fbody)
            hw_m = re.search(r"hw\s*=\s*(\w+)", fbody)
            fd = {"name": fname, "bits": f"{hi}:{lo}", "sw": sw_m.group(1) if sw_m else "rw", "hw": hw_m.group(1) if hw_m else "na"}
            if rst is not None:
                fd["reset"] = int(rst)
            fields.append(fd)
        reg = {"name": rname, "offset": hex(int(off, 0)), "fields": fields or [{"name": "val", "width": 32, "sw": "rw", "hw": "r"}]}
        if cnt:
            reg["array"] = {"count": int(cnt), "stride": hex(int(stride or "4", 0))}
        regs.append(reg)
    return {"ip": ip_name, "contract": {"aw": 8, "dw": 32}, "base": "0x10000000", "size": "0x100", "regs": regs}


def import_ipxact(path: pathlib.Path) -> dict:
    """将 IEEE 1685-2009 / 2014 / 2022 IP-XACT XML 导入为 {ip, regmap} 骨架。"""
    root = ET.parse(path).getroot()
    ns = root.tag.split("}")[0][1:] if root.tag.startswith("{") else ""
    p = f"{{{ns}}}" if ns else ""
    name = (root.findtext(f"{p}name") or path.stem).strip()
    version = (root.findtext(f"{p}version") or "0.1.0").strip()
    regs = []
    for r in root.findall(f".//{p}register"):
        rname = (r.findtext(f"{p}name") or "reg").strip()
        off_s = (r.findtext(f"{p}addressOffset") or "0").strip()
        off = int(off_s.replace("'h", "0x"), 0)
        fields = []
        for f in r.findall(f"{p}field"):
            fname = (f.findtext(f"{p}name") or "val").strip()
            lo = int(f.findtext(f"{p}bitOffset") or "0")
            bw = int(f.findtext(f"{p}bitWidth") or "32")
            acc = (f.findtext(f"{p}access") or "read-write").strip()
            sw = {"read-only": "r", "write-only": "w"}.get(acc, "rw")
            fields.append({"name": fname, "bits": f"{lo + bw - 1}:{lo}", "sw": sw, "hw": "r"})
        regs.append({"name": rname, "offset": hex(off), "fields": fields or [{"name": "val", "width": 32, "sw": "rw", "hw": "r"}]})
    return {
        "ip": {"name": name, "version": version, "spec": "0.3", "kind": "ip", "contract": {"ctrl": {"shape": "flat", "aw": 8, "dw": 32}}},
        "regmap": {"ip": name, "contract": {"aw": 8, "dw": 32}, "base": "0x10000000", "size": "0x100", "regs": regs},
    }


def import_svd(path: pathlib.Path) -> dict:
    """将 CMSIS-SVD XML 导入为 regmap.yaml 骨架。"""
    root = ET.parse(path).getroot()
    per = root.find(".//peripheral")
    name = (per.findtext("name") if per is not None else path.stem) or path.stem
    base = (per.findtext("baseAddress") if per is not None else "0x10000000") or "0x10000000"
    regs = []
    for r in root.findall(".//register"):
        rname = r.findtext("name") or "reg"
        off = r.findtext("addressOffset") or "0x0"
        fields = []
        for f in r.findall(".//field"):
            fname = f.findtext("name") or "val"
            lsb = int(f.findtext("bitOffset") or "0")
            bw = int(f.findtext("bitWidth") or "32")
            fields.append({"name": fname, "bits": f"{lsb + bw - 1}:{lsb}", "sw": "rw", "hw": "r"})
        regs.append({"name": rname, "offset": off, "fields": fields or [{"name": "val", "width": 32, "sw": "rw", "hw": "r"}]})
    return {"ip": name.lower(), "contract": {"aw": 8, "dw": 32}, "base": base, "size": "0x100", "regs": regs}


def import_flist(path: pathlib.Path) -> dict:
    """从 .f flist 或 RTL 顶层生成黑盒 ip.yaml 骨架。"""
    files = [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.strip().startswith(("#", "//"))]
    top = path.stem
    return {
        "name": top,
        "version": "0.1.0",
        "spec": "0.3",
        "kind": "ip",
        "lang": "sv",
        "emit": [{"kind": "foreign", "top": top, "sources": {"rtl": files}}],
    }


for _n, _ext, _desc, _fn in (
    ("rdl", ".rdl", "SystemRDL 2.0", import_rdl),
    ("ipxact", ".xml", "IP-XACT Component", import_ipxact),
    ("svd", ".svd", "CMSIS-SVD", import_svd),
    ("flist", ".f", "Verilog Flist", import_flist),
):
    ext.REGISTRY.register_importer(ext.ImporterSpec(name=_n, ext=_ext, desc=_desc, parse=_fn), override=True)
