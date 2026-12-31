"""Zero-dependency stdio JSON-RPC 2.0 Language Server (xirang-lsp)."""
from __future__ import annotations

import json
import sys
from typing import Any

import yaml

FORBIDDEN_L4_DEPS = {"amba", "tilelink", "wishbone", "obi", "avalon"}
_DOCS: dict[str, str] = {}


def diagnose_manifest(uri: str, text: str) -> list[dict[str, Any]]:
    """Run incremental XR-* checks on an open ip.yaml or workspace.yaml buffer."""
    diags: list[dict[str, Any]] = []
    if not uri.endswith(("ip.yaml", "workspace.yaml")):
        return diags
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as ex:
        return [{
            "range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}},
            "severity": 1,
            "code": "XR-YAML-001",
            "source": "xirang-lsp",
            "message": f"YAML parse error: {ex}",
        }]
    if not isinstance(data, dict):
        return diags
    if uri.endswith("ip.yaml"):
        layer = data.get("layer")
        if data.get("spec") == "2.0" and not layer:
            diags.append({
                "range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 8}},
                "severity": 2,
                "code": "XR-PKG-001",
                "source": "xirang-lsp",
                "message": "spec 2.0 manifest should declare explicit layer (L1..L6 or X-Target)",
            })
        if layer == "L4":
            deps = data.get("deps") or {}
            if isinstance(deps, dict):
                bad = sorted(set(deps) & FORBIDDEN_L4_DEPS)
                if bad:
                    diags.append({
                        "range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 8}},
                        "severity": 1,
                        "code": "XR-DIP-001",
                        "source": "xirang-lsp",
                        "message": f"L4 IP cannot structurally depend on bus repo(s): {bad}; move to dev_deps",
                    })
        if data.get("constraints"):
            from xirang.core.constraints import validate_constraints
            from xirang.core.errors import Bad
            knobs: dict[str, dict] = {}
            for k, v in (data.get("params") or {}).items():
                knobs[k] = v if isinstance(v, dict) else {"default": v}
            for k, v in (data.get("features") or {}).items():
                knobs[k] = v if isinstance(v, dict) else {"type": "bool", "default": v}
            try:
                validate_constraints(uri, data.get("constraints"), knobs)
            except Bad as exc:
                diags.append({
                    "range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 11}},
                    "severity": 1,
                    "code": "XR-PARAM-001",
                    "source": "xirang-lsp",
                    "message": str(exc),
                })
    return diags


def handle_rpc(
    msg: dict[str, Any],
    catalog: dict[str, str] | None = None,
    docs: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    store = docs if docs is not None else _DOCS
    method = msg.get("method", "")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "capabilities": {
                    "textDocumentSync": 1,
                    "completionProvider": {"triggerCharacters": [":", " "]},
                    "hoverProvider": True,
                }
            },
        }
    if method == "textDocument/didOpen":
        td = params.get("textDocument") or {}
        uri = str(td.get("uri", ""))
        text = str(td.get("text", ""))
        store[uri] = text
        return {
            "jsonrpc": "2.0",
            "method": "textDocument/publishDiagnostics",
            "params": {"uri": uri, "diagnostics": diagnose_manifest(uri, text)},
        }
    if method == "textDocument/didChange":
        td = params.get("textDocument") or {}
        uri = str(td.get("uri", ""))
        changes = params.get("contentChanges") or []
        text = str(changes[-1].get("text", "")) if changes else store.get(uri, "")
        store[uri] = text
        return {
            "jsonrpc": "2.0",
            "method": "textDocument/publishDiagnostics",
            "params": {"uri": uri, "diagnostics": diagnose_manifest(uri, text)},
        }
    if method == "textDocument/completion":
        cat = catalog or {
            "xrabi": "L1 ABI waist (ChanABI, BusABI, TechABI, SocketABI, PhyLinkABI)",
            "xrchan": "L2 elastic & async Gray-code CDC channels",
            "xrmath": "L2 stateless GF(2) / AES / CRC algebra",
            "xrphy": "L2 LineCodec PCS, DFI, MBIST, and ADPLL loops",
            "uart": "L4 UART controller",
            "gpio": "L4 GPIO controller",
        }
        items = [{"label": k, "detail": v} for k, v in sorted(cat.items())]
        return {"jsonrpc": "2.0", "id": req_id, "result": items}
    if method == "textDocument/hover":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"contents": {"kind": "markdown", "value": "OpenXiRang v0.6.0 PriceABI & sched.sigma ready"}},
        }
    if method == "shutdown":
        return {"jsonrpc": "2.0", "id": req_id, "result": None}
    return None


def main() -> int:
    buf = sys.stdin.buffer
    docs: dict[str, str] = {}
    while True:
        hdr = b""
        while b"\r\n\r\n" not in hdr:
            ch = buf.read(1)
            if not ch:
                return 0
            hdr += ch
        length = 0
        for line in hdr.decode("ascii", "ignore").splitlines():
            if line.lower().startswith("content-length:"):
                length = int(line.split(":", 1)[1].strip())
        body = buf.read(length)
        req = json.loads(body.decode("utf-8"))
        if req.get("method") == "exit":
            return 0
        rsp = handle_rpc(req, docs=docs)
        if rsp is not None:
            raw = json.dumps(rsp).encode("utf-8")
            sys.stdout.buffer.write(f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw)
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    raise SystemExit(main())
