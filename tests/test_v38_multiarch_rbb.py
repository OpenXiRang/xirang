"""Tests for v3.8 additions: MultiArch/SocCompose Lean 4, RemoteBitbangDmiTransport, TUI v0.7.6."""
from __future__ import annotations

import socket
import threading

from xirang.back.probe_io import RemoteBitbangDmiTransport, open_transport
from xirang.core import VERSION
from xirang.formal import emit_multiarch_spec_lean, emit_soc_compose_lean
from xirang.tui import BudgetViewModel, TargetBudget


class _MockRbbTapServer:
    """Minimal IEEE 1149.1 JTAG TAP (IRLEN=5) + 41-bit RISC-V DMI server over TCP remote_bitbang."""

    def __init__(self, idcode: int = 0x1DEAD001) -> None:
        self.idcode = idcode
        self.mem: dict[int, int] = {0x10: 0x00000011}
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self.port = self._srv.getsockname()[1]
        self._srv.listen(2)
        self._stop = False
        self._th = threading.Thread(target=self._run, daemon=True)
        self._th.start()

    def _run(self) -> None:
        self._srv.settimeout(5.0)
        try:
            conn, _ = self._srv.accept()
        except OSError:
            return
        with conn:
            state = "TLR"
            ir = 0x01
            shift_reg = 0
            shift_len = 0
            tdo = 0
            dmi_rsp = 0
            prev_tck = 0
            while not self._stop:
                data = conn.recv(4096)
                if not data:
                    break
                for b in data:
                    ch = chr(b)
                    if ch == "Q":
                        return
                    if ch == "R":
                        conn.sendall(b"1" if tdo else b"0")
                        continue
                    if ch in "01234567":
                        v = ord(ch) - ord("0")
                        tck, tms, tdi = (v >> 2) & 1, (v >> 1) & 1, v & 1
                        if prev_tck == 0 and tck == 1:
                            if state == "TLR":
                                state = "TLR" if tms else "RTI"
                            elif state == "RTI":
                                state = "SEL_DR" if tms else "RTI"
                            elif state == "SEL_DR":
                                state = "SEL_IR" if tms else "CAP_DR"
                            elif state == "CAP_DR":
                                shift_reg = self.idcode if ir == 0x01 else dmi_rsp
                                shift_len = 0
                                tdo = shift_reg & 1
                                state = "EX1_DR" if tms else "SH_DR"
                            elif state == "SH_DR":
                                w = 32 if ir == 0x01 else 41
                                tdo = shift_reg & 1
                                shift_reg = (shift_reg >> 1) | ((tdi & 1) << (w - 1))
                                shift_len += 1
                                if tms:
                                    state = "EX1_DR"
                                else:
                                    tdo = shift_reg & 1
                            elif state == "EX1_DR":
                                state = "UPD_DR" if tms else "PAU_DR"
                            elif state == "UPD_DR":
                                if ir == 0x11:
                                    op = shift_reg & 0x3
                                    wdata = (shift_reg >> 2) & 0xFFFFFFFF
                                    addr = (shift_reg >> 34) & 0x7F
                                    if op == 1:
                                        dmi_rsp = ((addr & 0x7F) << 34) | ((self.mem.get(addr, 0) & 0xFFFFFFFF) << 2)
                                    elif op == 2:
                                        self.mem[addr] = wdata
                                        dmi_rsp = ((addr & 0x7F) << 34) | (wdata << 2)
                                state = "SEL_DR" if tms else "RTI"
                            elif state == "SEL_IR":
                                state = "TLR" if tms else "CAP_IR"
                            elif state == "CAP_IR":
                                shift_reg = 0x01
                                shift_len = 0
                                tdo = shift_reg & 1
                                state = "EX1_IR" if tms else "SH_IR"
                            elif state == "SH_IR":
                                tdo = shift_reg & 1
                                shift_reg = (shift_reg >> 1) | ((tdi & 1) << 4)
                                shift_len += 1
                                if tms:
                                    state = "EX1_IR"
                                else:
                                    tdo = shift_reg & 1
                            elif state == "EX1_IR":
                                state = "UPD_IR" if tms else "PAU_IR"
                            elif state == "UPD_IR":
                                ir = shift_reg & 0x1F
                                state = "SEL_DR" if tms else "RTI"
                        prev_tck = tck

    def close(self) -> None:
        self._stop = True
        try:
            self._srv.close()
        except OSError:
            pass


def test_multiarch_and_soc_compose_lean_emit():
    ma = emit_multiarch_spec_lean()
    sc = emit_soc_compose_lean()
    assert ma.startswith("import Std.Tactic.BVDecide\n")
    assert sc.startswith("import Std.Tactic.BVDecide\n")
    for tok in ("class ArchSpec", "Rv64State", "Aa64State", "La64State", "Mp64State", "Xx64State"):
        assert tok in ma
    for tok in ("decode_disjoint", "soc_uart_write_leaves_gpio_unchanged", "soc_shoumu_safe_w1c_preserves_irq"):
        assert tok in sc
    assert "sorry" not in ma and "sorry" not in sc
    assert "axiom" not in ma and "axiom" not in sc


def test_remote_bitbang_dmi_transport():
    srv = _MockRbbTapServer(idcode=0x1DEAD001)
    try:
        tr = open_transport(f"rbb://127.0.0.1:{srv.port}")
        assert isinstance(tr, RemoteBitbangDmiTransport)
        with tr:
            assert tr.read_idcode() == 0x1DEAD001
            assert tr.read32(0x10) == 0x00000011
            tr.write32(0x10, 0x00000301)
            assert tr.read32(0x10) == 0x00000301
    finally:
        srv.close()


def test_tui_dynamic_version_tz_and_board_selector():
    vm = BudgetViewModel("demo_soc", [TargetBudget("fpgatarget-xc7", "LUT6", 1850.0, 11.5, 100.0, 48, 125)])
    html_out = vm.export_html()
    assert f"OpenXiRang v{VERSION}" in html_out
    assert "v0.6.0" not in html_out
    assert 'id="tzSel"' in html_out
    assert 'id="boardSel"' in html_out
    assert "\u2014" not in html_out
