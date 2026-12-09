"""TechABI 物理插座能力匹配与分级 SocketABI 约束验证。"""
from collections.abc import Mapping


DEFAULT_TARGETS = {"pdkics55", "pdksky130", "pdkihp130", "fpgatarget", "simbehav"}
DEFAULT_TECH_CAPS = {
    "tech.sram", "tech.pad", "tech.clk", "tech.pwr", "tech.phy", "tech.flow",
}


def check_capabilities(res, pkgs: Mapping, *, target: str | None = None) -> list[dict]:
    """核对激活目标与工作区包能否满足全部 requires 与 CoreSocket 档位契约。"""
    findings: list[dict] = []
    provided: set[str] = set()
    active = target or ((pkgs.get(res.top).ip.get("target") if pkgs.get(res.top) else None))

    for p in pkgs.values():
        if p.kind == "target":
            if active and p.name != active:
                continue
            provided.update(p.ip.get("provides") or ())
        elif p.ip.get("provides"):
            provided.update(p.ip.get("provides") or ())

    if (active is None or active in DEFAULT_TARGETS) and not any(
        p.kind == "target" and (active is None or p.name == active) for p in pkgs.values()
    ):
        provided.update(DEFAULT_TECH_CAPS)

    used_names = [res.top] + sorted({i.of for _, i in res.walk()})
    for pname in used_names:
        pkg = pkgs.get(pname)
        if pkg is None:
            continue
        for req in pkg.ip.get("requires") or ():
            if req not in provided:
                code = "XR-TECH-001" if str(req).startswith("tech.") else "XR-SOC-001"
                findings.append({
                    "code": code,
                    "level": "error",
                    "pkg": pname,
                    "message": f"{pname}: 所需能力 {req!r} 未被激活目标 {active or 'default'} 或组件满足",
                })
        sock = pkg.ip.get("socket") or {}
        if isinstance(sock, Mapping) and sock.get("kind") == "core":
            tier = str(sock.get("tier") or "")
            if tier == "M" and (sock.get("coherent") or sock.get("iface") == "CohIf"):
                findings.append({
                    "code": "XR-SOC-001",
                    "level": "error",
                    "pkg": pname,
                    "message": f"{pname}: CoreSocket Tier-M 微核禁止直接绑定一致性 CohIf",
                })
    return findings
