"""Context-managed silicon probe transports (OpenOCD TCL, UART rescue, loopback sim)."""
from __future__ import annotations

import socket
from types import TracebackType
from typing import Protocol


class ProbeTransport(Protocol):
    def __enter__(self) -> ProbeTransport: ...
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...
    def read32(self, addr: int) -> int: ...
    def write32(self, addr: int, value: int) -> None: ...


class LoopbackSimTransport:
    """Deterministic in-memory MMIO register transport for host testing and CI."""

    def __init__(self, initial: dict[int, int] | None = None) -> None:
        self._mem: dict[int, int] = {k & ~3: v & 0xFFFFFFFF for k, v in (initial or {}).items()}
        self._open = False

    def __enter__(self) -> LoopbackSimTransport:
        self._open = True
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._open = False

    def read32(self, addr: int) -> int:
        if not self._open:
            raise RuntimeError("transport is closed")
        return self._mem.get(addr & ~3, 0)

    def write32(self, addr: int, value: int) -> None:
        if not self._open:
            raise RuntimeError("transport is closed")
        self._mem[addr & ~3] = value & 0xFFFFFFFF


class OpenOcdTclTransport:
    """OpenOCD TCP TCL RPC transport speaking \x1a-delimited mdw/mww commands."""

    def __init__(self, host: str = "127.0.0.1", port: int = 6666, timeout: float = 10.0) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._sock: socket.socket | None = None

    def __enter__(self) -> OpenOcdTclTransport:
        self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self._sock.settimeout(self.timeout)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    def cmd(self, tcl: str) -> str:
        if self._sock is None:
            raise RuntimeError("OpenOCD TCL transport is closed")
        self._sock.sendall(tcl.encode("utf-8") + b"\x1a")
        buf = bytearray()
        while True:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionError("OpenOCD TCL socket closed unexpectedly")
            end = chunk.find(b"\x1a")
            if end >= 0:
                buf.extend(chunk[:end])
                break
            buf.extend(chunk)
        return buf.decode("utf-8", errors="replace").strip()

    def read32(self, addr: int) -> int:
        out = self.cmd(f"mdw {addr & ~3:#x}")
        toks = out.replace(":", " ").split()
        if not toks:
            raise RuntimeError(f"Empty OpenOCD mdw response for {addr:#x}")
        return int(toks[-1], 16) & 0xFFFFFFFF

    def write32(self, addr: int, value: int) -> None:
        self.cmd(f"mww {addr & ~3:#x} {value & 0xFFFFFFFF:#x}")


class UartRescueTransport:
    """Line-oriented TCP/bridge transport matching SafeBootRom peek/poke console."""

    def __init__(self, host: str = "127.0.0.1", port: int = 7777, timeout: float = 10.0) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._sock: socket.socket | None = None

    def __enter__(self) -> UartRescueTransport:
        self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self._sock.settimeout(self.timeout)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    def _xfer(self, line: str) -> str:
        if self._sock is None:
            raise RuntimeError("UART rescue transport is closed")
        self._sock.sendall((line + "\n").encode("ascii"))
        buf = bytearray()
        while b"\n" not in buf:
            chunk = self._sock.recv(1024)
            if not chunk:
                break
            buf.extend(chunk)
        return buf.decode("ascii", errors="replace").strip()

    def read32(self, addr: int) -> int:
        out = self._xfer(f"R {addr & ~3:08x}")
        return int(out.split()[-1], 16) & 0xFFFFFFFF

    def write32(self, addr: int, value: int) -> None:
        self._xfer(f"W {addr & ~3:08x} {value & 0xFFFFFFFF:08x}")


def open_transport(uri: str, initial: dict[int, int] | None = None) -> ProbeTransport:
    """Parse loopback | openocd://host:port | uart://host:port transport URIs."""
    if uri == "loopback":
        return LoopbackSimTransport(initial)
    if uri.startswith("openocd://"):
        hp = uri.removeprefix("openocd://")
        host, _, port_s = hp.partition(":")
        return OpenOcdTclTransport(host or "127.0.0.1", int(port_s) if port_s else 6666)
    if uri.startswith("uart://"):
        hp = uri.removeprefix("uart://")
        host, _, port_s = hp.partition(":")
        return UartRescueTransport(host or "127.0.0.1", int(port_s) if port_s else 7777)
    raise ValueError(f"Unsupported probe transport URI: {uri}")
