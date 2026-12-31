"""Post-elaboration parameter and port parity verifier (XR-PARAM-002)."""
from __future__ import annotations

import pathlib
import re
from collections.abc import Mapping
from typing import Any

from xirang.core.manifest import Pkg
from xirang.core.when import match_when


def _extract_sv_header(src: str, top: str) -> tuple[set[str], dict[str, str]] | None:
    """Parse Verilog/SV module header parameters and port directions without requiring pyslang."""
    m = re.search(rf"\bmodule\s+{re.escape(top)}\b([^;]*);", src)
    if not m:
        return None
    header = re.sub(r"//[^\n]*", "", m.group(1))
    header = re.sub(r"/\*.*?\*/", "", header, flags=re.S)
    params: set[str] = set()
    ports: dict[str, str] = {}
    pm = re.search(r"#\s*\((.*?)\)\s*\(", header, flags=re.S)
    body = header
    if pm:
        pblk = pm.group(1)
        for tok in re.finditer(r"\bparameter\b[^=,)]*?\b([A-Za-z_][A-Za-z0-9_]*)\s*=", pblk):
            params.add(tok.group(1))
        body = header[pm.end() - 1 :]
    for d, name in re.findall(r"\b(input|output|inout)\b[^,;)]*?\b([A-Za-z_][A-Za-z0-9_]*)\s*(?=[,);]|$)", body):
        ports[name] = d
    return params, ports


def _find_sv_header(pkg: Pkg, top: str, files: list[pathlib.Path]) -> tuple[set[str], dict[str, str]] | None:
    for fp in files:
        if not fp.is_file() or fp.suffix not in (".v", ".sv"):
            continue
        txt = fp.read_text(encoding="utf-8", errors="ignore")
        hit = _extract_sv_header(txt, top)
        if hit is not None:
            return hit
    return None


def _sv_files_for(pkg: Pkg, fe: Mapping[str, Any]) -> list[pathlib.Path]:
    out: list[pathlib.Path] = []
    for item in fe.get("rtl") or []:
        raw = item if isinstance(item, str) else item.get("file", "")
        if not raw:
            continue
        p = pkg.root / raw
        if p.is_file():
            out.append(p)
        else:
            out.extend(sorted(pkg.root.glob(raw)))
    return out


def param_rtl_parity(pkg: Pkg, resolved_vals: Mapping[str, Any] | None = None) -> list[str]:
    """Verify declared ip.yaml knobs and foreign ports match actual RTL sources."""
    errs: list[str] = []
    knobs = pkg.knobs()
    test_cfg = pkg.ip.get("test") or {}
    exempt_feats = set(test_cfg.get("unused_features") or [])

    fe = pkg.foreign_emit()
    if fe is not None:
        top = str(fe["top"])
        files = _sv_files_for(pkg, fe)
        hdr = _find_sv_header(pkg, top, files)
        if hdr is not None:
            rtl_params, rtl_ports = hdr
            for pname in (fe.get("params") or {}):
                if rtl_params and pname not in rtl_params:
                    errs.append(f"XR-PARAM-002 {pkg.name}: foreign param {pname!r} missing on RTL module {top!r}")
            raw_ports = fe.get("ports") or []
            port_items = (
                list(raw_ports.values()) if isinstance(raw_ports, Mapping) else list(raw_ports)
            )
            for pspec in port_items:
                if not isinstance(pspec, Mapping):
                    continue
                if not match_when(pspec.get("when"), resolved_vals, missing_ok=True):
                    continue
                sigs: list[str] = []
                if isinstance(pspec.get("map"), Mapping):
                    sigs.extend(str(v) for v in pspec["map"].values() if isinstance(v, str))
                elif pspec.get("signal"):
                    sigs.append(str(pspec["signal"]))
                elif pspec.get("name"):
                    sigs.append(str(pspec["name"]))
                want_dir = pspec.get("dir")
                for sig in sigs:
                    if rtl_ports and sig not in rtl_ports:
                        errs.append(f"XR-PARAM-002 {pkg.name}: port {sig!r} missing on RTL module {top!r}")
                    elif want_dir and rtl_ports.get(sig) and rtl_ports[sig] != want_dir:
                        errs.append(
                            f"XR-PARAM-002 {pkg.name}: port {sig!r} direction mismatch (manifest={want_dir}, rtl={rtl_ports[sig]})"
                        )
        return errs

    has_bsv = any(e.get("kind") == "bsv" for e in (pkg.ip.get("emit") or []))
    if not has_bsv:
        return errs
    srcs = [
        f
        for d in pkg.dirs("hwsrc")
        if d.is_dir()
        for f in sorted(list(d.rglob("*.bsv")) + list(d.rglob("*.bs")))
    ]
    if not srcs:
        return errs
    parts = [f.read_text(encoding="utf-8", errors="ignore") for f in srcs]
    for e in pkg.ip.get("emit") or []:
        parts.append(str(e.get("pins") or ""))
    if (rm := pkg.root / "regmap.yaml").is_file():
        parts.append(rm.read_text(encoding="utf-8", errors="ignore"))
    blob = "\n".join(parts)
    for k, spec in knobs.items():
        if spec.get("kind") == "feature" and k not in exempt_feats:
            if not re.search(rf"\b{re.escape(k)}\b", blob):
                errs.append(f"XR-PARAM-002 {pkg.name}: feature knob {k!r} is never referenced in hwsrc (ghost knob)")
        elif spec.get("kind") == "param" and k not in exempt_feats:
            if not re.search(rf"\b{re.escape(k)}\b", blob):
                errs.append(f"XR-PARAM-002 {pkg.name}: numeric param {k!r} is never referenced in hwsrc (ghost param)")
    return errs
