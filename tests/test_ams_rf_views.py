"""Unit tests for 7-view MacroViews, Touchstone .s2p parity, AMS metrics, RfSpiceRunner, and RF tech gating."""
import math
from types import SimpleNamespace

import pytest

from xirang.back.spice_lvs import (
    LibNgspiceCosimRunner,
    RfSpiceRunner,
    compute_adc_linearity,
    compute_fft_sndr_enob,
    estimate_iip3_dbm,
)
from xirang.core.ams_model import AmsMetricsReceipt, MacroViews, RfMetricsReceipt
from xirang.gen.macro_parity import check_macro_parity, check_touchstone_s2p, parse_touchstone_ports
from xirang.solve.capability import check_capabilities


def test_macro_views_6_and_7():
    v6 = MacroViews("bgr", "a.v", "a_rnm.sv", "a.lib", "a.lef", "a.gds", "a.sp")
    assert len(v6.required_paths()) == 6
    v7 = MacroViews("lna", "l.v", "l_rnm.sv", "l.lib", "l.lef", "l.gds", "l.sp", sparams="l.s2p")
    assert len(v7.required_paths()) == 7 and v7.required_paths()[-1] == "l.s2p"
    ams = AmsMetricsReceipt("sar_cdac", vref_v=1.201, tempco_ppm_c=28.5, dnl_lsb=0.4, inl_lsb=0.6, sndr_db=65.2, enob_bits=10.54)
    rf = RfMetricsReceipt("lna", freq_ghz=2.44, s11_db=-14.2, s21_db=17.8, s12_db=-26.0, s22_db=-12.5, nf_db=1.9, iip3_dbm=-4.5)
    assert ams.enob_bits > 10.0 and rf.s21_db > 15.0


def test_touchstone_s2p_parity_and_corruption():
    good_s2p = (
        "! 2.4 GHz test\n"
        "# GHz S RI R 50\n"
        "2.400000 -0.100000 0.020000 5.100000 0.200000 0.010000 0.000000 -0.120000 0.010000\n"
        "2.440000 -0.080000 0.010000 5.400000 0.150000 0.010000 0.000000 -0.110000 0.010000\n"
    )
    assert parse_touchstone_ports(good_s2p) == 2
    assert check_touchstone_s2p(good_s2p) == []

    rtl = "module lna (input rf_in, output rf_out); endmodule"
    lib = "cell(lna) { pin(rf_in){} pin(rf_out){} pg_pin(VDD){} pg_pin(VSS){} }"
    lef = "MACRO lna\n  PIN rf_in\n  PIN rf_out\n  PIN VDD\n  PIN VSS\nEND lna\n"
    sp = ".subckt lna rf_in rf_out VDD VSS\n.ends\n"
    assert check_macro_parity(rtl, lib, lef, sp, sparams_txt=good_s2p) == []

    bad_non_mono = good_s2p.replace("2.440000", "2.390000")
    errs = check_touchstone_s2p(bad_non_mono)
    assert errs and "monotonic" in errs[0]

    bad_cols = "# GHz S RI R 50\n2.40 0.1 0.2 0.3\n"
    assert check_touchstone_s2p(bad_cols)


def test_adc_linearity_and_fft_enob():
    ramp = list(range(0, 64))
    dnl, inl = compute_adc_linearity(ramp, n_bits=6)
    assert dnl == 0.0 and inl == 0.0
    n = 128
    samples = [math.sin(2.0 * math.pi * 7.0 * i / n) + 1e-4 * math.sin(2.0 * math.pi * 19.0 * i / n) for i in range(n)]
    sndr, enob = compute_fft_sndr_enob(samples)
    assert sndr > 60.0 and enob > 9.5
    assert estimate_iip3_dbm(-2.0, -56.0, -20.0) == 7.0


def test_rf_spice_runner_live_matched_network():
    runner = RfSpiceRunner()
    if not runner.available():
        pytest.skip("ngspice not installed")
    # Simple matched LC pi-attenuator/through check
    s2p, rows = runner.extract_s2p("Rthru in out 1\n", "in", "out", 2.40, 2.48, 5, z0=50.0)
    assert check_touchstone_s2p(s2p) == []
    assert len(rows) == 5
    mid = rows[2]
    assert mid["s11_db"] < -20.0
    assert -0.5 < mid["s21_db"] < 0.1
    cosim = LibNgspiceCosimRunner()
    assert cosim.available()


class _DummyRes:
    def __init__(self, top: str, insts: list[str]):
        self.top = top
        self._insts = insts

    def walk(self):
        return [(name, SimpleNamespace(name=name, of=name)) for name in self._insts]


def test_xr_tech_002_rf_sige_frontend_gating():
    pkgs = {
        "top_rf": SimpleNamespace(name="top_rf", kind="ip", ip={"target": "pdksky130"}),
        "rf_fe": SimpleNamespace(name="rf_fe", kind="ip", ip={"requires": ["tech.rf.sige_frontend"]}),
        "pdksky130": SimpleNamespace(name="pdksky130", kind="target", ip={"provides": ["tech.sram", "tech.analog.stdcell_synth"]}),
        "pdkics55": SimpleNamespace(name="pdkics55", kind="target", ip={"provides": ["tech.sram", "tech.phy.oversample"]}),
        "pdkihp130": SimpleNamespace(name="pdkihp130", kind="target", ip={"provides": ["tech.sram", "tech.analog.stdcell_synth", "tech.rf.sige_frontend"]}),
    }
    res = _DummyRes("top_rf", ["rf_fe"])
    assert len(check_capabilities(res, pkgs, target="pdksky130")) == 1
    assert len(check_capabilities(res, pkgs, target="pdkics55")) == 1
    assert check_capabilities(res, pkgs, target="pdkihp130") == []
