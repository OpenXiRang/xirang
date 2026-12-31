"""Black-box user-journey E2E suite driving installed console scripts only."""
from __future__ import annotations

import ast
import json
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _bin(name: str) -> str:
    cand = pathlib.Path(sys.executable).parent / name
    if cand.is_file() and os.access(cand, os.X_OK):
        return str(cand)
    found = shutil.which(name)
    if found:
        return found
    raise AssertionError(f"Console script not installed: {name}")


def _run(args: list[str], cwd: pathlib.Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "XIRANG")}
    return subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=True, check=check, timeout=60)


def _lsp_frame(msg: dict[str, object]) -> bytes:
    raw = json.dumps(msg).encode("utf-8")
    return f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw


def _read_lsp_msg(stream) -> dict[str, object]:
    hdr = b""
    while b"\r\n\r\n" not in hdr:
        ch = stream.read(1)
        assert ch, "LSP server closed stdout unexpectedly"
        hdr += ch
    length = 0
    for line in hdr.decode("ascii", "ignore").splitlines():
        if line.lower().startswith("content-length:"):
            length = int(line.split(":", 1)[1].strip())
    body = stream.read(length)
    return json.loads(body.decode("utf-8"))


def test_user_e2e_has_zero_internal_imports() -> None:
    tree = ast.parse(pathlib.Path(__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("xirang"), f"Internal import forbidden: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("xirang"), f"Internal import forbidden: {node.module}"


def test_cli_help_version_and_error_ux(tmp_path: pathlib.Path) -> None:
    readme = ROOT / "README.md"
    assert readme.is_file() and readme.stat().st_size > 100

    assert "0.7.2" in _run([_bin("xirang"), "-V"], cwd=tmp_path).stdout
    assert "shoumu" in _run([sys.executable, "-m", "xirang.smu", "--version"], cwd=tmp_path).stdout
    ran_help = _run([_bin("ran"), "--help"], cwd=tmp_path).stdout
    assert "new" in ran_help and "tui" in ran_help and "padring" in ran_help and "abi" in ran_help
    smu_help = _run([sys.executable, "-m", "xirang.smu", "--help"], cwd=tmp_path).stdout
    assert "backends" in smu_help and "convert" in smu_help and "gen" in smu_help and "probe" in smu_help

    bad_cmd = _run([_bin("ran"), "non_existent_subcmd"], cwd=tmp_path, check=False)
    assert bad_cmd.returncode != 0
    assert "Traceback" not in (bad_cmd.stdout + bad_cmd.stderr)

    bad_pkg = _run([_bin("ran"), "lint", "missing_pkg_xyz"], cwd=tmp_path, check=False)
    assert bad_pkg.returncode != 0
    assert "Traceback" not in (bad_pkg.stdout + bad_pkg.stderr)


def test_ran_new_to_padring_and_tui_user_flow(tmp_path: pathlib.Path) -> None:
    ran = _bin("ran")
    tpls = _run([ran, "new", "--list"], cwd=tmp_path).stdout
    assert "ip/regmap" in tpls and "target" in tpls and "lib" in tpls

    _run([ran, "new", "xrabi", "-t", "lib", "--dir", str(tmp_path / "xrabi"), "--vcs", "none"], cwd=tmp_path)
    _run([ran, "new", "simbehav", "-t", "target", "--dir", str(tmp_path / "simbehav"), "--vcs", "none"], cwd=tmp_path)
    pkg_dir = tmp_path / "demotimer"
    _run([ran, "new", "demotimer", "-t", "ip/regmap", "--dir", str(pkg_dir), "--vcs", "none"], cwd=tmp_path)
    assert (pkg_dir / "ip.yaml").is_file()

    p = ["-p", str(tmp_path)]
    assert "demotimer" in _run([ran, *p, "list"], cwd=tmp_path).stdout
    assert "demotimer" in _run([ran, *p, "show", "demotimer"], cwd=tmp_path).stdout
    _run([ran, *p, "inspect", "demotimer"], cwd=pkg_dir)
    _run([ran, *p, "tree", "demotimer"], cwd=pkg_dir)
    _run([ran, *p, "lock", "demotimer", "-o", str(pkg_dir / "xirang.lock")], cwd=pkg_dir)
    assert (pkg_dir / "xirang.lock").is_file()
    _run([ran, *p, "lint", "demotimer"], cwd=pkg_dir)

    solved = tmp_path / "solved.json"
    _run([ran, *p, "solve", "demotimer", "--json", "-o", str(solved)], cwd=pkg_dir)
    assert json.loads(solved.read_text(encoding="utf-8"))

    gen_dir = tmp_path / "gen"
    _run([ran, *p, "gen", "demotimer", "-o", str(gen_dir), "--tb"], cwd=pkg_dir)
    assert any(gen_dir.iterdir())

    abi_sv = tmp_path / "demo_abi.sv"
    abi_scala = tmp_path / "demo_abi.scala"
    _run([ran, *p, "abi", "demotimer", "--lang", "sv", "-o", str(abi_sv)], cwd=pkg_dir)
    _run([ran, *p, "abi", "demotimer", "--lang", "chisel", "-o", str(abi_scala)], cwd=pkg_dir)
    assert abi_sv.is_file() and abi_sv.stat().st_size > 0
    assert abi_scala.is_file() and abi_scala.stat().st_size > 0

    pad_def = tmp_path / "pad_def"
    _run([ran, "padring", "demotimer", "-o", str(pad_def)], cwd=pkg_dir)
    pad_names = {x.name for x in pad_def.iterdir()}
    for suffix in (".sv", ".def", ".sdc", ".upf", ".bsdl", "_ballmap.csv", ".kicad_sym"):
        assert any(n.endswith(suffix) for n in pad_names), f"Missing padring output *{suffix}: {pad_names}"

    snap = tmp_path / "snap.json"
    snap.write_text(json.dumps({
        "chip": "demotimer",
        "clocks": [{"name": "sys", "freq_mhz": 100.0}],
        "powers": [{"name": "aon", "vdd_mv": 1200, "switchable": False}],
        "pads": [
            {"name": "clk", "side": "north", "direction": "input"},
            {"name": "vdd", "side": "east", "direction": "power"},
            {"name": "vss", "side": "west", "direction": "ground"},
        ],
    }), encoding="utf-8")
    pad_snap = tmp_path / "pad_snap"
    _run([ran, "padring", "demotimer", "--snapshot", str(snap), "-o", str(pad_snap)], cwd=pkg_dir)
    assert (pad_snap / "demotimer_padring.sv").is_file()

    tui_ansi = _run([ran, "tui", "demotimer"], cwd=pkg_dir).stdout
    assert "XiRang Budget Workbench" in tui_ansi and "pdkics55" in tui_ansi

    budget_html = tmp_path / "budget.html"
    _run([ran, "tui", "demotimer", "--html", str(budget_html)], cwd=pkg_dir)
    html_txt = budget_html.read_text(encoding="utf-8")
    assert "XiRang Budget" in html_txt and "OpenXiRang v0.6.0" in html_txt and "fpgatarget" in html_txt

    schema_dir = tmp_path / "schema"
    _run([ran, "schema", "-o", str(schema_dir)], cwd=pkg_dir)
    schemas = list(schema_dir.glob("*.json"))
    assert schemas and all(json.loads(x.read_text(encoding="utf-8")) for x in schemas)


def test_smu_sdk_convert_compile_gen_and_probe(tmp_path: pathlib.Path) -> None:
    smu_cmd = [sys.executable, "-m", "xirang.smu"]
    bk_lines = [ln for ln in _run([*smu_cmd, "backends"], cwd=tmp_path).stdout.splitlines() if ln.strip()]
    assert len(bk_lines) == 16
    assert any("tock-registers" in ln and "[default rust]" in ln for ln in bk_lines)

    svd = tmp_path / "demo_uart.svd"
    svd.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<device schemaVersion="1.3" xmlns:xs="http://www.w3.org/2001/XMLSchema-instance">
  <name>DemoSoc</name>
  <peripherals>
    <peripheral>
      <name>UART0</name>
      <baseAddress>0x10000000</baseAddress>
      <addressBlock><offset>0x0</offset><size>0x100</size><usage>registers</usage></addressBlock>
      <registers>
        <register>
          <name>CTRL</name><addressOffset>0x00</addressOffset><size>32</size><access>read-write</access>
          <fields><field><name>EN</name><bitOffset>0</bitOffset><bitWidth>1</bitWidth></field></fields>
        </register>
        <register>
          <name>STATUS</name><addressOffset>0x04</addressOffset><size>32</size><access>read-write</access>
          <fields><field><name>TXE</name><bitOffset>0</bitOffset><bitWidth>1</bitWidth></field></fields>
        </register>
        <register>
          <name>BAUD</name><addressOffset>0x08</addressOffset><size>32</size><access>read-write</access>
        </register>
      </registers>
    </peripheral>
  </peripherals>
</device>
""",
        encoding="utf-8",
    )

    out_dir = tmp_path / "sdk"
    out_dir.mkdir()
    tock_rs = out_dir / "uart_tock.rs"
    c_hdr = out_dir / "uart_struct.h"
    cpp_hdr = out_dir / "uart_cpp.hpp"
    dts_file = out_dir / "demo.dts"

    _run([*smu_cmd, "convert", str(svd), "-b", "tock-registers", "--with-tests", "-o", str(tock_rs)], cwd=tmp_path)
    _run([*smu_cmd, "convert", str(svd), "-b", "c-struct", "--with-tests", "-o", str(c_hdr)], cwd=tmp_path)
    _run([*smu_cmd, "convert", str(svd), "-b", "cpp-constexpr", "--with-tests", "-o", str(cpp_hdr)], cwd=tmp_path)
    _run([*smu_cmd, "convert", str(svd), "-b", "dts", "-o", str(dts_file)], cwd=tmp_path)

    assert "register_bitfields" in tock_rs.read_text(encoding="utf-8")

    c_test = out_dir / "uart_struct_test.c"
    if c_test.is_file() and shutil.which("gcc"):
        c_bin = out_dir / "c_test_bin"
        _run(["gcc", "-std=c11", "-Wall", "-Wextra", "-Werror", str(c_test), "-o", str(c_bin)], cwd=out_dir)
        _run([str(c_bin)], cwd=out_dir)

    cpp_test = out_dir / "uart_cpp_test.cpp"
    if cpp_test.is_file() and shutil.which("g++"):
        cpp_bin = out_dir / "cpp_test_bin"
        _run(["g++", "-std=c++20", "-Wall", "-Wextra", "-Werror", str(cpp_test), "-o", str(cpp_bin)], cwd=out_dir)
        _run([str(cpp_bin)], cwd=out_dir)

    if shutil.which("dtc"):
        _run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", str(out_dir / "demo.dtb"), str(dts_file)], cwd=out_dir)
        assert (out_dir / "demo.dtb").stat().st_size > 0

    for target in ("embassy-rs", "linux-drv", "zephyr-drv", "qemu-dev", "renode-cs", "verilator-dpi"):
        tgt_dir = tmp_path / f"gen_{target}"
        _run([*smu_cmd, "gen", "--target", target, "--name", "DemoUart", "--with-tests", "-o", str(tgt_dir)], cwd=tmp_path)
        assert any(p.stat().st_size > 0 for p in tgt_dir.iterdir())

    assert "uart0.ctrl" in _run([*smu_cmd, "probe", "dump"], cwd=tmp_path).stdout
    assert "uart0.ctrl = 0x" in _run([*smu_cmd, "probe", "read", "uart0.ctrl"], cwd=tmp_path).stdout
    assert "0x00000000" in _run([*smu_cmd, "probe", "write", "uart0.ctrl.en=0"], cwd=tmp_path).stdout
    assert "ber_upper_bound" in _run([*smu_cmd, "probe", "ber", "--bits", "100000"], cwd=tmp_path).stdout
    assert "PASS" in _run([*smu_cmd, "probe", "mbist"], cwd=tmp_path).stdout


def test_xirang_lsp_stdio_session(tmp_path: pathlib.Path) -> None:
    proc = subprocess.Popen(
        [_bin("xirang-lsp")],
        cwd=tmp_path,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin and proc.stdout
    try:
        proc.stdin.write(_lsp_frame({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}))
        proc.stdin.flush()
        init_rsp = _read_lsp_msg(proc.stdout)
        assert init_rsp["id"] == 1 and init_rsp["result"]["capabilities"]["hoverProvider"] is True

        proc.stdin.write(_lsp_frame({"jsonrpc": "2.0", "id": 2, "method": "textDocument/completion", "params": {}}))
        proc.stdin.flush()
        comp_rsp = _read_lsp_msg(proc.stdout)
        assert comp_rsp["id"] == 2 and isinstance(comp_rsp["result"], list) and len(comp_rsp["result"]) >= 3

        proc.stdin.write(_lsp_frame({"jsonrpc": "2.0", "id": 3, "method": "textDocument/hover", "params": {}}))
        proc.stdin.flush()
        hov_rsp = _read_lsp_msg(proc.stdout)
        assert hov_rsp["id"] == 3 and "v0.6.0" in hov_rsp["result"]["contents"]["value"]

        proc.stdin.write(_lsp_frame({"jsonrpc": "2.0", "id": 4, "method": "shutdown"}))
        proc.stdin.flush()
        shut_rsp = _read_lsp_msg(proc.stdout)
        assert shut_rsp["id"] == 4 and shut_rsp["result"] is None

        proc.stdin.write(_lsp_frame({"jsonrpc": "2.0", "method": "exit"}))
        proc.stdin.flush()
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
