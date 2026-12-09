import pathlib
import yaml

from xirang_back.sv import Port
from xirang_core.manifest import Pkg
from xirang_core.resolve import resolve
from xirang_gen import assemble, bvi, wrap


def test_bvi_profiles_registered_and_generate_apb4():
    profs = bvi.all_profiles()
    for name in (
        "ahb5", "apb4", "axi4-lite", "wishbone", "tl-ul",
        "obi-mgr", "obi-tgt", "regbus-tgt", "wb-mgr", "wb-tgt",
        "litex-csr-tgt", "tl-ul-mgr", "tl-ul-tgt", "avalon-mgr", "avalon-tgt",
    ):
        assert name in profs
    assert len(profs) >= 15
    buses = wrap.all_buses()
    for b in ("apb4", "axi4-lite", "wishbone", "litex-csr", "tl-ul", "obi", "regbus", "avalon-mm"):
        assert b in buses
    assert len(buses) >= 8

    e = {
        "top": "apb_dev",
        "clock": {"port": "pclk"},
        "reset": {"port": "presetn", "active": "low"},
        "ports": [{
            "endpoint": "ctrl", "kind": "transaction", "role": "target",
            "profile": "apb4", "prefix": "s_",
        }],
    }
    ports = {
        "s_paddr": Port("s_paddr", "in", 32),
        "s_psel": Port("s_psel", "in", 1),
        "s_penable": Port("s_penable", "in", 1),
        "s_pwrite": Port("s_pwrite", "in", 1),
        "s_pwdata": Port("s_pwdata", "in", 32),
        "s_prdata": Port("s_prdata", "out", 32),
    }
    txt, eps = bvi.generate("apb_dev", e, ports, {})
    assert "import Apb4::*;" in txt
    assert "function Apb4SlavePins ctrlView" in txt
    assert len(eps) == 1


def test_ecosystem_bvi_views():
    cases = [
        ("obi-mgr", "import Obi::*;", "function ObiMgrPins busView", {
            "m_req": Port("m_req", "out", 1), "m_we": Port("m_we", "out", 1),
            "m_addr": Port("m_addr", "out", 32), "m_wdata": Port("m_wdata", "out", 32),
            "m_gnt": Port("m_gnt", "in", 1), "m_rvalid": Port("m_rvalid", "in", 1),
            "m_rdata": Port("m_rdata", "in", 32),
        }),
        ("obi-tgt", "import Obi::*;", "function ObiTgtPins busView", {
            "s_req": Port("s_req", "in", 1), "s_we": Port("s_we", "in", 1),
            "s_addr": Port("s_addr", "in", 32), "s_wdata": Port("s_wdata", "in", 32),
            "s_gnt": Port("s_gnt", "out", 1), "s_rvalid": Port("s_rvalid", "out", 1),
            "s_rdata": Port("s_rdata", "out", 32),
        }),
        ("regbus-tgt", "import Regbus::*;", "function RegbusTgtPins busView", {
            "rb_valid": Port("rb_valid", "in", 1), "rb_write": Port("rb_write", "in", 1),
            "rb_addr": Port("rb_addr", "in", 32), "rb_wdata": Port("rb_wdata", "in", 32),
            "rb_rdata": Port("rb_rdata", "out", 32),
        }),
        ("wb-mgr", "import Wishbone::*;", "function WbMgrPins busView", {
            "wb_cyc_o": Port("wb_cyc_o", "out", 1), "wb_stb_o": Port("wb_stb_o", "out", 1),
            "wb_we_o": Port("wb_we_o", "out", 1), "wb_adr_o": Port("wb_adr_o", "out", 32),
            "wb_dat_o": Port("wb_dat_o", "out", 32), "wb_ack_i": Port("wb_ack_i", "in", 1),
            "wb_dat_i": Port("wb_dat_i", "in", 32),
        }),
        ("litex-csr-tgt", "import LiteCsr::*;", "function LiteCsrTgtPins busView", {
            "csr_adr": Port("csr_adr", "in", 32), "csr_we": Port("csr_we", "in", 1),
            "csr_dat_w": Port("csr_dat_w", "in", 32), "csr_dat_r": Port("csr_dat_r", "out", 32),
        }),
        ("tl-ul-mgr", "import Tilelink::*;", "function TlulMgrPins busView", {
            "tl_a_valid": Port("tl_a_valid", "out", 1), "tl_a_opcode": Port("tl_a_opcode", "out", 3),
            "tl_a_address": Port("tl_a_address", "out", 32), "tl_a_data": Port("tl_a_data", "out", 32),
            "tl_a_ready": Port("tl_a_ready", "in", 1), "tl_d_valid": Port("tl_d_valid", "in", 1),
            "tl_d_data": Port("tl_d_data", "in", 32),
        }),
        ("avalon-tgt", "import Avalon::*;", "function AvmmTgtPins busView", {
            "av_read": Port("av_read", "in", 1), "av_write": Port("av_write", "in", 1),
            "av_address": Port("av_address", "in", 32), "av_writedata": Port("av_writedata", "in", 32),
            "av_readdata": Port("av_readdata", "out", 32),
        }),
    ]
    for prof, imp, fn, ports in cases:
        pre = next(iter(ports)).split("_", 1)[0] + "_"
        e = {
            "top": "mod_top",
            "clock": {"port": "clk"},
            "reset": {"port": "rst_n", "active": "low"},
            "ports": [{"endpoint": "bus", "kind": "transaction",
                       "role": "manager" if prof.endswith("-mgr") else "target",
                       "profile": prof, "prefix": pre}],
        }
        txt, eps = bvi.generate("mod_top", e, ports, {})
        assert imp in txt
        assert fn in txt
        assert len(eps) == 1


def test_assemble_foreign_target_slowv(tmp_path: pathlib.Path):
    for name, prof, pre, pdict in (
        ("pulp_periph", "obi-tgt", "obi_", {
            "obi_req": Port("obi_req", "in", 1), "obi_we": Port("obi_we", "in", 1),
            "obi_addr": Port("obi_addr", "in", 32), "obi_wdata": Port("obi_wdata", "in", 32),
            "obi_gnt": Port("obi_gnt", "out", 1), "obi_rvalid": Port("obi_rvalid", "out", 1),
            "obi_rdata": Port("obi_rdata", "out", 32),
        }),
        ("litex_csr", "litex-csr-tgt", "csr_", {
            "csr_adr": Port("csr_adr", "in", 32), "csr_we": Port("csr_we", "in", 1),
            "csr_dat_w": Port("csr_dat_w", "in", 32), "csr_dat_r": Port("csr_dat_r", "out", 32),
        }),
    ):
        ws = tmp_path / name
        (ws / "dev" / "rtl").mkdir(parents=True)
        (ws / "dev" / "rtl" / "dev.v").write_text("module dev_top; endmodule\n", encoding="utf-8")
        ip = {
            "name": "dev", "version": "0.1.0", "spec": "0.3", "kind": "ip", "lang": "verilog",
            "contract": {"version": 1, "ctrl": {"shape": "flat", "aw": 12, "dw": 32}},
            "emit": [{
                "kind": "foreign", "lang": "verilog", "top": "dev_top", "rtl": ["rtl/dev.v"],
                "clock": {"port": "clk"}, "reset": {"port": "rst_n", "active": "low"},
                "ports": [{"endpoint": "ctrl", "kind": "transaction", "role": "target",
                           "profile": prof, "prefix": pre}],
            }],
        }
        (ws / "dev" / "ip.yaml").write_text(yaml.safe_dump(ip, sort_keys=False), encoding="utf-8")
        (ws / "soc").mkdir()
        soc = {
            "name": "soc", "version": "0.1.0", "spec": "0.3", "kind": "ip", "bus": "obi",
            "instances": [{"name": "d0", "of": "dev", "addr": 0x10000000}],
        }
        (ws / "soc" / "ip.yaml").write_text(yaml.safe_dump(soc, sort_keys=False), encoding="utf-8")
        pkgs = {n: Pkg(ws / n) for n in ("dev", "soc")}
        res = resolve("soc", [ws])
        txt, extra, _ = assemble.assemble_bundle(res, pkgs, "Soc", foreign_ports={"d0": pdict})
        assert "DevBvi.bsv" in extra
        assert "import Obi::*;" in txt
        assert "d0_ctrl_tgt" in txt
        assert "slowv[0] = slowDevice(" in txt
