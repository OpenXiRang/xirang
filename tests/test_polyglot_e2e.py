"""Veryl / Amaranth / VHDL(GHDL) 多语言真实综合与仿真端到端验证。"""
import importlib.util
import os
import pathlib
import shutil
import subprocess

import pytest
from xirang.back.polyglot_drivers import AmaranthDriver, ClashDriver, VerylDriver


def _find_tool(name: str) -> str | None:
    if found := shutil.which(name):
        return found
    for d in (
        pathlib.Path.home() / ".local/bin",
        pathlib.Path.home() / ".local/share/ecc/tools/oss-cad-suite/20260827/bin",
    ):
        cand = d / name
        if cand.is_file():
            return str(cand)
    return None


@pytest.mark.skipif(_find_tool("veryl") is None, reason="veryl not installed")
def test_veryl_real_build_and_verilator_lint(tmp_path, monkeypatch):
    veryl = _find_tool("veryl")
    assert veryl is not None
    monkeypatch.setenv("PATH", f"{pathlib.Path(veryl).parent}:{os.environ.get('PATH', '')}")

    src_dir = tmp_path / "veryl_proj"
    out_dir = src_dir / "out"
    (src_dir / "src").mkdir(parents=True)
    (src_dir / "Veryl.toml").write_text(
        '[project]\nname = "xr_smoke"\nversion = "0.1.0"\n'
        '[build]\ntarget = {type = "directory", path = "out"}\n',
        encoding="utf-8",
    )
    (src_dir / "src/XrSmoke.veryl").write_text(
        "module XrSmoke (\n"
        "    clk: input clock,\n"
        "    rst: input reset,\n"
        "    a: input logic<8>,\n"
        "    y: output logic<8>,\n"
        ") {\n"
        "    always_ff {\n"
        "        if_reset { y = 8'd0; } else { y = a; }\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )

    res = VerylDriver.elaborate(src_dir, out_dir)
    assert res["rc"] == 0
    sv_files = list(out_dir.rglob("XrSmoke.sv"))
    assert sv_files, "veryl did not emit XrSmoke.sv"
    assert "module xr_smoke_XrSmoke" in sv_files[0].read_text(encoding="utf-8")

    if verilator := shutil.which("verilator"):
        subprocess.run([verilator, "--lint-only", str(sv_files[0])], check=True)


@pytest.mark.skipif(
    importlib.util.find_spec("amaranth") is None or _find_tool("yosys") is None,
    reason="amaranth or yosys not installed",
)
def test_amaranth_real_elaboration_and_verilator_lint(tmp_path, monkeypatch):
    yosys = _find_tool("yosys")
    assert yosys is not None
    monkeypatch.setenv("PATH", f"{pathlib.Path(yosys).parent}:{os.environ.get('PATH', '')}")

    src_dir = tmp_path / "am_src"
    out_dir = tmp_path / "am_out"
    src_dir.mkdir()
    script = src_dir / "gen_cnt.py"
    script.write_text(
        "import pathlib, sys\n"
        "from amaranth import Elaboratable, Module, Signal\n"
        "from amaranth.back import verilog\n"
        "class XrCnt(Elaboratable):\n"
        "    def __init__(self):\n"
        "        self.y = Signal(8)\n"
        "    def elaborate(self, platform):\n"
        "        m = Module()\n"
        "        m.d.sync += self.y.eq(self.y + 1)\n"
        "        return m\n"
        "dut = XrCnt()\n"
        "out = pathlib.Path(sys.argv[1])\n"
        "out.mkdir(parents=True, exist_ok=True)\n"
        "(out / 'XrCnt.v').write_text(verilog.convert(dut, name='XrCnt', ports=[dut.y]), encoding='utf-8')\n",
        encoding="utf-8",
    )

    res = AmaranthDriver.elaborate(src_dir, out_dir, extra_args=[str(script), str(out_dir)])
    assert res["rc"] == 0
    v_file = out_dir / "XrCnt.v"
    assert v_file.is_file()
    assert "module XrCnt" in v_file.read_text(encoding="utf-8")

    if verilator := shutil.which("verilator"):
        subprocess.run([verilator, "--lint-only", str(v_file)], check=True)


@pytest.mark.skipif(_find_tool("ghdl") is None, reason="ghdl not installed")
def test_vhdl_ghdl_real_sim(tmp_path):
    ghdl = _find_tool("ghdl")
    assert ghdl is not None
    vhd = tmp_path / "xr_smoke.vhd"
    vhd.write_text(
        "library ieee;\n"
        "use ieee.std_logic_1164.all;\n"
        "use ieee.numeric_std.all;\n"
        "entity xr_smoke_tb is end entity;\n"
        "architecture sim of xr_smoke_tb is\n"
        "  signal acc : unsigned(7 downto 0) := to_unsigned(40, 8);\n"
        "begin\n"
        "  process begin\n"
        "    wait for 1 ns;\n"
        "    acc <= acc + 2;\n"
        "    wait for 1 ns;\n"
        "    assert acc = to_unsigned(42, 8) report \"mismatch\" severity failure;\n"
        "    report \"GHDL_OK\";\n"
        "    wait;\n"
        "  end process;\n"
        "end architecture;\n",
        encoding="utf-8",
    )
    subprocess.run([ghdl, "-a", "--std=08", str(vhd)], cwd=tmp_path, check=True)
    subprocess.run([ghdl, "-e", "--std=08", "xr_smoke_tb"], cwd=tmp_path, check=True)
    proc = subprocess.run([ghdl, "-r", "--std=08", "xr_smoke_tb"], cwd=tmp_path, check=True, capture_output=True, text=True)
    assert "GHDL_OK" in (proc.stdout + proc.stderr)


@pytest.mark.skipif(_find_tool("clash") is None, reason="clash not installed")
def test_clash_live_elaboration(tmp_path):
    src_dir = tmp_path / "src"
    out_dir = tmp_path / "out"
    src_dir.mkdir(parents=True, exist_ok=True)
    hs_file = src_dir / "XrAdd.hs"
    hs_file.write_text(
        "module XrAdd where\n"
        "import Clash.Prelude\n"
        "topEntity :: Unsigned 8 -> Unsigned 8 -> Unsigned 8\n"
        "topEntity a b = a + b\n",
        encoding="utf-8",
    )
    res = ClashDriver.elaborate(src_dir, out_dir, extra_args=[str(hs_file)])
    assert res["rc"] == 0
    v_files = list(out_dir.rglob("*.v"))
    assert v_files, f"no Verilog generated under {out_dir}"
    assert any("topEntity" in f.read_text(encoding="utf-8") for f in v_files)
    if verilator := shutil.which("verilator"):
        subprocess.run([verilator, "--lint-only", *[str(f) for f in v_files]], check=True)
