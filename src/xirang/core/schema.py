"""从权威白名单同源生成 JSON Schema，供 IDE 智能补全与静态校验使用。"""
from . import manifest


def export_schemas() -> dict[str, dict]:
    """返回 ip.schema.json / regmap.schema.json / workspace.schema.json 三份 Schema。"""
    ip_schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "XiRang IP / Assembly Manifest (ip.yaml)",
        "type": "object",
        "required": ["name", "version"],
        "additionalProperties": False,
        "properties": {
            k: ({"type": "string"} if k in ("name", "version", "spec", "kind", "mode", "bus", "target")
                else {"type": ["object", "array", "string", "boolean"]})
            for k in sorted(manifest.TOP_KEYS - {"__path__"})
        },
    }
    ip_schema["properties"]["kind"] = {"type": "string", "enum": ["ip", "library", "target"]}
    ip_schema["properties"]["mode"] = {"type": "string", "enum": ["universal", "waist"]}
    ip_schema["properties"]["asic"] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {k: {} for k in sorted(manifest.ASIC_KEYS)},
    }
    regmap_schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "XiRang Register Map (regmap.yaml)",
        "type": "object",
        "required": ["ip", "regs"],
        "properties": {
            "ip": {"type": "string"},
            "contract": {"type": "object"},
            "base": {"type": ["integer", "string"]},
            "size": {"type": ["integer", "string"]},
            "params": {"type": "array", "items": {"type": "string"}},
            "reg_shift": {"type": "integer"},
            "reg_io_width": {"type": "integer"},
            "regs": {"type": "array"},
            "regfiles": {"type": "array"},
            "mems": {"type": "array"},
            "enums": {"type": "object"},
        },
    }
    ws_schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "XiRang Workspace Manifest (workspace.yaml)",
        "type": "object",
        "required": ["xirang-workspace"],
        "properties": {
            "xirang-workspace": {"type": "integer", "const": 1},
            "members": {"type": "array", "items": {"type": "string"}},
            "workspaces": {"type": "array", "items": {"type": "string"}},
            "deps": {"type": "object"},
            "env": {"type": "object"},
            "defaults": {"type": "object"},
            "diagnostics": {"type": "object"},
            "plugins": {"type": "array"},
            "hooks": {"type": "object"},
            "patch": {"type": "object"},
            "fragments": {"type": "object"},
            "tasks": {"type": "object"},
        },
    }
    price_schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "XiRang Target Price Calibration (price/<target>.yaml)",
        "type": "object",
        "required": ["target"],
        "properties": {
            "target": {"type": "string"},
            "model": {"type": "string", "enum": ["linear-additive", "measured-points", "points-additive"]},
            "metric": {"type": "string", "enum": ["um2", "lut", "ff", "bram", "dsp"]},
            "base": {"type": ["object", "number"]},
            "params": {"type": "object"},
            "features": {"type": "object"},
            "margin": {"type": "number"},
            "error": {"type": "object"},
            "corner": {"type": "object"},
            "measured": {"type": "array"},
        },
    }
    return {
        "ip.schema.json": ip_schema,
        "regmap.schema.json": regmap_schema,
        "workspace.schema.json": ws_schema,
        "price.schema.json": price_schema,
    }


def export_pkg_config_schema(pkg: manifest.Pkg) -> dict:
    """Export per-package JSON Schema Draft 2020-12 covering params, features, guards, depends, and constraints."""
    knobs = pkg.knobs()
    props: dict[str, dict] = {}
    for name, spec in sorted(knobs.items()):
        entry: dict = {}
        ktype = spec.get("type")
        if ktype == "bool":
            entry["type"] = "boolean"
        elif ktype == "choice":
            entry["enum"] = list(spec.get("values") or [])
        elif ktype == "int":
            entry["type"] = "integer"
            if (rng := spec.get("range")) and len(rng) >= 2:
                entry["minimum"] = rng[0]
                entry["maximum"] = rng[1]
        else:
            entry["type"] = "string"
        if "default" in spec and spec["default"] is not None:
            entry["default"] = spec["default"]
        if desc := spec.get("desc"):
            entry["description"] = str(desc)
        props[name] = entry

    all_of: list[dict] = []
    for g in pkg.guards():
        cond = {
            k: ({"enum": list(v)} if isinstance(v, list) else {"const": v})
            for k, v in g["when"].items()
            if "." not in k
        }
        narrow = {k: {"enum": list(v)} for k, v in g["narrow"].items() if "." not in k}
        if cond and narrow:
            all_of.append({
                "if": {"properties": cond, "required": list(cond)},
                "then": {"properties": narrow},
                "x-why": g["why"],
            })

    for name, spec in sorted(knobs.items()):
        for dep in (spec.get("depends") or []):
            if dep in knobs and spec.get("type") == "bool":
                all_of.append({
                    "if": {"properties": {dep: {"const": False}}, "required": [dep]},
                    "then": {"properties": {name: {"const": False}}},
                })

    expr_rules: list[dict] = []
    for c in pkg.constraints():
        when = c.get("when") or {}
        msg = c.get("msg") or c.get("why") or ""
        if "then" in c:
            then_props = {
                k: ({"enum": list(v)} if isinstance(v, list) else {"const": v})
                for k, v in c["then"].items()
                if "." not in k
            }
            if then_props:
                if when:
                    cond = {
                        k: ({"enum": list(v)} if isinstance(v, list) else {"const": v})
                        for k, v in when.items()
                        if "." not in k
                    }
                    if cond:
                        rule = {"if": {"properties": cond, "required": list(cond)}, "then": {"properties": then_props}}
                        if msg:
                            rule["x-msg"] = msg
                        all_of.append(rule)
                else:
                    rule = {"properties": then_props}
                    if msg:
                        rule["x-msg"] = msg
                    all_of.append(rule)
        if "expr" in c:
            expr_rules.append({"when": when, "expr": c["expr"], "msg": msg})

    doc: dict = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"XiRang Config Schema for {pkg.name}",
        "type": "object",
        "additionalProperties": False,
        "properties": props,
    }
    if all_of:
        doc["allOf"] = all_of
    if expr_rules:
        doc["x-xirang-expr-constraints"] = expr_rules
    return doc
