"""Tests for Wave B deep integration: OpenOCD/UART transports, 4-side padring, LSP diagnostics, interactive TUI, adapter BSV."""
from __future__ import annotations

import socket
import threading

from xirang.lsp import handle_rpc
from xirang.tui import BudgetViewModel, InstanceBudget, TargetBudget
from xirang.back.probe_io import OpenOcdTclTransport, UartRescueTransport, open_transport
from xirang.core.ams_model import PadSlotIR
from xirang.gen.padring_emit import emit_adapter_bsv, emit_padring_def, emit_padring_sv


def _serve_tcl_mock() -> tuple[int, threading.Thread, dict[int, int]]:
    mem: dict[int, int] = {0x1000: 0xDEADBEEF}
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def worker() -> None:
        conn, _ = srv.accept()
        with conn:
            buf = b""
            while True:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
                while b"\x1a" in buf:
                    raw, buf = buf.split(b"\x1a", 1)
                    toks = raw.decode("utf-8").strip().split()
                    if toks[0] == "mdw":
                        addr = int(toks[1], 16)
                        conn.sendall(f"{addr:#010x}: {mem.get(addr, 0):08x}\x1a".encode("utf-8"))
                    elif toks[0] == "mww":
                        addr = int(toks[1], 16)
                        mem[addr] = int(toks[2], 16)
                        conn.sendall(b"\x1a")
        srv.close()

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    return port, th, mem


def test_openocd_tcl_and_uart_transports() -> None:
    port, th, mem = _serve_tcl_mock()
    with open_transport(f"openocd://127.0.0.1:{port}") as tp:
        assert isinstance(tp, OpenOcdTclTransport)
        assert tp.read32(0x1000) == 0xDEADBEEF
        tp.write32(0x1004, 0xCAFEBABE)
        assert tp.read32(0x1004) == 0xCAFEBABE
    th.join(timeout=5)
    assert mem[0x1004] == 0xCAFEBABE

    # UART rescue transport over loopback TCP
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    uport = srv.getsockname()[1]
    umem = {0x2000: 0x12345678}

    def uwork() -> None:
        conn, _ = srv.accept()
        with conn:
            buf = b""
            while True:
                chunk = conn.recv(1024)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    ln, buf = buf.split(b"\n", 1)
                    toks = ln.decode("ascii").split()
                    if toks[0] == "R":
                        a = int(toks[1], 16)
                        conn.sendall(f"{umem.get(a, 0):08x}\n".encode("ascii"))
                    elif toks[0] == "W":
                        umem[int(toks[1], 16)] = int(toks[2], 16)
                        conn.sendall(b"OK\n")
        srv.close()

    ut = threading.Thread(target=uwork, daemon=True)
    ut.start()
    with open_transport(f"uart://127.0.0.1:{uport}") as utp:
        assert isinstance(utp, UartRescueTransport)
        assert utp.read32(0x2000) == 0x12345678
        utp.write32(0x2004, 0x0BADF00D)
        assert utp.read32(0x2004) == 0x0BADF00D
    ut.join(timeout=5)


def test_padring_four_side_and_adapter_bsv() -> None:
    pads = [
        PadSlotIR("clk", "north", "input"),
        PadSlotIR("tx", "south", "output"),
        PadSlotIR("vdd", "east", "power"),
        PadSlotIR("vss", "west", "ground"),
    ]
    sv = emit_padring_sv("demo", pads, target="pdkihp130")
    df = emit_padring_def("demo", pads, die_w_um=1000, die_h_um=800, target="pdkihp130")
    assert "sg13g2_IOPadInOut30mA" in sv
    assert "corner_nw sg13g2_IOPadInOut30mA_CORNER" in df
    assert "( 500000 800000 ) S ;" in df  # north edge
    assert "( 500000 0 ) N ;" in df       # south edge
    assert "( 1000000 400000 ) W ;" in df # east edge
    assert "( 0 400000 ) E ;" in df       # west edge

    imps, decls = emit_adapter_bsv([
        {"from": "a", "to": "b", "cdc": True, "bridge": "width", "width": 64},
        {"from": "c", "to": "d", "cdc": False, "bridge": "burst"},
        {"from": "e", "to": "f", "cdc": False, "bridge": "rob"},
    ])
    assert {"import BusAsyncBridge::*;", "import WidthConv::*;", "import BurstSplit::*;", "import RobTracker::*;"} == set(imps)
    joined = "\n".join(decls)
    assert "mkBusAsyncBridge" in joined and "mkWidthConv" in joined and "mkBurstSplit" in joined and "mkRobTracker" in joined


def test_lsp_didopen_didchange_diagnostics() -> None:
    docs: dict[str, str] = {}
    bad = "name: foo\nspec: '2.0'\nlayer: L4\ndeps:\n  amba: ^0.1\n"
    rsp1 = handle_rpc({
        "jsonrpc": "2.0",
        "method": "textDocument/didOpen",
        "params": {"textDocument": {"uri": "file:///foo/ip.yaml", "text": bad}},
    }, docs=docs)
    assert rsp1 and rsp1["method"] == "textDocument/publishDiagnostics"
    assert any(d["code"] == "XR-DIP-001" for d in rsp1["params"]["diagnostics"])

    good = "name: foo\nspec: '2.0'\nlayer: L4\ndeps:\n  xrabi: ^0.1\ndev_deps:\n  amba: ^0.1\n"
    rsp2 = handle_rpc({
        "jsonrpc": "2.0",
        "method": "textDocument/didChange",
        "params": {"textDocument": {"uri": "file:///foo/ip.yaml"}, "contentChanges": [{"text": good}]},
    }, docs=docs)
    assert rsp2 and rsp2["params"]["diagnostics"] == []


def test_tui_interactive_html_controls() -> None:
    vm = BudgetViewModel(
        "soc-demo",
        [TargetBudget("pdkics55", "um2", 42000.0, 2.1, 100.0, 48, 66)],
        instances=[
            InstanceBudget("cpu", "core", 0.6, 1.2, 8, 0x0, 0x1000),
            InstanceBudget("uart0", "io", 0.4, 0.9, 16, 0x10000000, 0x1000),
        ],
    )
    html = vm.export_html()
    assert 'id="freqSlider"' in html and 'data-inst="cpu"' in html and 'id="mapStatus"' in html
    assert "OpenXiRang v0.7.8" in html and "recompute()" in html
