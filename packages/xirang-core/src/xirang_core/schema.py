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
