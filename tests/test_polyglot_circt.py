"""CIRCT (firtool) 真实 FIRRTL -> SystemVerilog 降维与语法校验。"""
import pathlib
import shutil
import subprocess

import pytest
from xirang.back.polyglot_drivers import CirctDriver


def _find_firtool() -> str | None:
    if found := shutil.which("firtool"):
        return found
    cand = pathlib.Path.home() / ".local/bin/firtool"
    return str(cand) if cand.is_file() else None


@pytest.mark.skipif(_find_firtool() is None, reason="firtool not installed")
def test_circt_firtool_real_elaboration_and_sv_compile(tmp_path, monkeypatch):
    firtool = _find_firtool()
    assert firtool is not None
    monkeypatch.setenv("PATH", f"{pathlib.Path(firtool).parent}:{shutil.os.environ.get('PATH', '')}")

    src_dir = tmp_path / "src"
    out_dir = tmp_path / "out"
    src_dir.mkdir()
    fir_file = src_dir / "XrSmoke.fir"
    fir_file.write_text(
        "FIRRTL version 3.3.0\n"
        "circuit XrSmoke :\n"
        "  module XrSmoke :\n"
        "    input clock : Clock\n"
        "    input reset : UInt<1>\n"
        "    input a : UInt<8>\n"
        "    output y : UInt<8>\n"
        "    reg r : UInt<8>, clock with : (reset => (reset, UInt<8>(0)))\n"
        "    connect r, a\n"
        "    connect y, r\n",
        encoding="utf-8",
    )

    res = CirctDriver.elaborate(src_dir, out_dir, extra_args=[str(fir_file)])
    assert res["rc"] == 0
    sv_files = sorted(out_dir.glob("*.sv"))
    assert sv_files, "firtool did not emit any .sv file"
    sv_text = sv_files[0].read_text(encoding="utf-8")
    assert "module XrSmoke" in sv_text

    if verilator := shutil.which("verilator"):
        subprocess.run(
            [verilator, "--lint-only", "-Wall", "-Wno-UNUSEDSIGNAL", str(sv_files[0])],
            check=True,
        )
