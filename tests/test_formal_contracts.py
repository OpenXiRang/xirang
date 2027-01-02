"""Tests for AssemblyIR x TickIR coupling, bidirectional Verilog equiv, AsyncTickMachine, and CLI."""
from __future__ import annotations

import json
import pathlib
import textwrap

from xirang.cli import main as cli_main
from xirang.core.tick import AsyncTickMachine, Expr, Property, Signal, TickModule
from xirang.formal import (
    check_async_interleaving_z3,
    emit_verilog_from_tickir,
    find_yosys,
    lift_verilog_to_tickir,
    verify_pkg_abi_formal,
    verify_pkg_cdc_formal,
    verify_pkg_pwr_formal,
    verify_pkg_reg_formal,
    verify_pkg_sched_formal,
    verify_tickir_roundtrip_equiv,
    verify_workspace_formal,
)


def test_roundtrip_tickir_verilog_equiv(tmp_path: pathlib.Path) -> None:
    if not find_yosys():
        return
    sv = tmp_path / "acc_u.sv"
    sv.write_text(
        textwrap.dedent(
            """            module acc_u(
              input logic clk,
              input logic rst,
              input logic en,
              input logic [7:0] d,
              output logic [7:0] q
            );
              logic [7:0] acc;
              always_ff @(posedge clk) begin
                if (rst) acc <= 8'd0;
                else if (en) acc <= acc + d;
              end
              assign q = acc;
            endmodule
            """
        ),
        encoding="utf-8",
    )
    mod = lift_verilog_to_tickir(sv, top="acc_u")
    v_txt = emit_verilog_from_tickir(mod)
    assert "module acc_u" in v_txt
    res = verify_tickir_roundtrip_equiv(sv, top="acc_u")
    assert res["ok"], res
    assert res["z3_miter"]["ok"], res
    assert res["yosys_equiv"]["ok"], res


def test_async_interleaving_gray_passes_and_binary_mutant_killed() -> None:
    ok_res = verify_pkg_cdc_formal({"name": "fifo", "params": {"fifoDepth": {"default": 16}}})
    assert ok_res["ok"], ok_res
    assert ok_res["async_interleaving"]["ok"], ok_res

    w = 4
    c_var = Expr.var("c", w)
    c_inc = Expr.binary("add", c_var, Expr.const(1, w), w)
    src_bad = TickModule(
        name="src_bin",
        inputs=[Signal("inc", 1, "input")],
        outputs=[Signal("ptr_out", w, "output")],
        states=[Signal("c", w, "state", init=3)],
        next_state={"c": Expr.ite(Expr.var("inc", 1), c_inc, c_var)},
        output_exprs={"ptr_out": c_var},
    )
    dst_mod = TickModule(
        name="dst_sync",
        inputs=[Signal("ptr_in", w, "input")],
        outputs=[Signal("sync_out", w, "output")],
        states=[Signal("s0", w, "state", init=3), Signal("s1", w, "state", init=3)],
        next_state={"s0": Expr.var("ptr_in", w), "s1": Expr.var("s0", w)},
        output_exprs={"sync_out": Expr.var("s1", w)},
    )
    diff = Expr.binary("xor", Expr.var("dst.s0", w), Expr.var("dst.s1", w), w)
    hamming_le_1 = Expr.binary(
        "eq",
        Expr.binary("and", diff, Expr.binary("sub", diff, Expr.const(1, w), w), w),
        Expr.const(0, w),
        1,
    )
    bad_mach = AsyncTickMachine(
        name="bad_bin_cdc",
        domains={"src": src_bad, "dst": dst_mod},
        bindings=(("src", "ptr_out", "dst", "ptr_in"),),
        properties=(Property("hamming_le_1", hamming_le_1, kind="assert", code="XR-CDC-FORMAL"),),
    )
    assert bad_mach.check_well_formed() == []
    bad_res = check_async_interleaving_z3(bad_mach, depth=4, engine="z3")
    assert not bad_res["ok"], f"binary CDC mutant should have been killed: {bad_res}"


def test_five_contract_theorems_pass_and_kill_mutants() -> None:
    reg_mod = TickModule(
        name="reg_out",
        inputs=[Signal("req", 1, "input")],
        outputs=[Signal("rsp", 1, "output")],
        states=[Signal("q", 1, "state", init=0)],
        next_state={"q": Expr.var("req", 1)},
        output_exprs={"rsp": Expr.var("q", 1)},
    )
    comb_mod = TickModule(
        name="comb_leak",
        inputs=[Signal("req", 1, "input")],
        outputs=[Signal("rsp", 1, "output")],
        output_exprs={"rsp": Expr.var("req", 1)},
    )
    ip_no_comb = {"name": "demo", "sched": {"sigma": {"ctrl": {"req_to_rsp": False}}}}
    assert verify_pkg_sched_formal(ip_no_comb, reg_mod)["ok"]
    bad_sched = verify_pkg_sched_formal(ip_no_comb, comb_mod)
    assert not bad_sched["ok"] and bad_sched["violations"], bad_sched

    ip_cdc_ok = {"cdc_crossings": [{"name": "tx_ptr", "src_clk": "clk_a", "dst_clk": "clk_b", "sync": "async_fifo"}]}
    ip_cdc_bad = {"cdc_crossings": [{"name": "raw_sig", "src_clk": "clk_a", "dst_clk": "clk_b", "sync": "none"}]}
    assert verify_pkg_cdc_formal(ip_cdc_ok)["ok"]
    assert not verify_pkg_cdc_formal(ip_cdc_bad)["ok"]

    ip_pwr_ok = {
        "power_domains": {"pd_npu": {"kind": "switchable"}, "pd_aon": {"kind": "always_on"}},
        "power_crossings": [{"src": "pd_npu", "dst": "pd_aon", "iso": "clamp_0"}],
    }
    ip_pwr_bad = {
        "power_domains": {"pd_npu": {"kind": "switchable"}, "pd_aon": {"kind": "always_on"}},
        "power_crossings": [{"src": "pd_npu", "dst": "pd_aon", "iso": "none"}],
    }
    pwr_ok = verify_pkg_pwr_formal(ip_pwr_ok)
    assert pwr_ok["ok"] and pwr_ok["iso_crossings_proved"] == 1
    assert not verify_pkg_pwr_formal(ip_pwr_bad)["ok"]

    regmap_ok = {
        "contract": {"aw": 8, "dw": 32},
        "regs": [
            {
                "name": "ctrl_sts",
                "offset": 0x00,
                "fields": [
                    {"name": "en", "bits": "0:0", "sw": "rw", "reset": 0},
                    {"name": "mode", "bits": "3:1", "sw": "rw", "reset": 0},
                    {"name": "irq_done", "bits": "8:8", "sw": "w1c", "reset": 0},
                    {"name": "irq_err", "bits": "9:9", "sw": "w1c", "reset": 0},
                ],
            }
        ],
    }
    reg_res = verify_pkg_reg_formal(regmap_ok)
    assert reg_res["ok"] and reg_res["registers_proved"] == 1 and reg_res["fields_proved"] == 4
    regmap_bad = {
        "contract": {"aw": 8, "dw": 32},
        "regs": [
            {
                "name": "broken",
                "fields": [
                    {"name": "a", "bits": "3:0", "sw": "rw"},
                    {"name": "b", "bits": "5:2", "sw": "w1c"},
                ],
            }
        ],
    }
    assert not verify_pkg_reg_formal(regmap_bad)["ok"]

    ip_abi_ok = {"name": "uart", "kind": "ip", "layer": "L4", "deps": {"xrabi": "^0.1"}, "dev_deps": {"amba": "^0.1"}}
    ip_abi_bad = {"name": "uart", "kind": "ip", "layer": "L4", "deps": {"xrabi": "^0.1", "amba": "^0.1"}}
    assert verify_pkg_abi_formal(ip_abi_ok)["ok"]
    assert not verify_pkg_abi_formal(ip_abi_bad)["ok"]


def test_workspace_formal_and_cli_integration(tmp_path: pathlib.Path, capsys) -> None:
    pkg = tmp_path / "demo_ip"
    pkg.mkdir()
    (pkg / "ip.yaml").write_text(
        textwrap.dedent(
            """            name: demo_ip
            version: 0.1.0
            spec: '2.1'
            kind: ip
            layer: L4
            lang: verilog
            deps:
              xrabi: ^0.1
            params:
              fifoDepth: { type: int, default: 8 }
            sched:
              sigma:
                ctrl:
                  req_to_rdy: false
                  req_to_rsp: false
            """
        ),
        encoding="utf-8",
    )
    (pkg / "regmap.yaml").write_text(
        textwrap.dedent(
            """            ip: demo_ip
            contract: { aw: 8, dw: 32 }
            regs:
              - name: ctrl
                offset: 0x00
                fields:
                  - { name: en, bits: "0:0", sw: rw, reset: 0 }
                  - { name: irq, bits: "1:1", sw: w1c, reset: 0 }
            """
        ),
        encoding="utf-8",
    )
    wf = verify_workspace_formal(pkg)
    assert wf["ok"] and wf["packages_checked"] == 1 and wf["registers_proved"] == 1 and wf["fields_proved"] == 2

    rc_chk = cli_main(["check", str(pkg), "--formal"])
    out_chk = capsys.readouterr().out
    assert rc_chk == 0 and "PASS" in out_chk and "regs=1" in out_chk, out_chk

    if find_yosys():
        sv = tmp_path / "reg_pipe.sv"
        sv.write_text(
            "module reg_pipe(input logic clk, input logic req, output logic rsp);\n"
            "  logic q;\n"
            "  always_ff @(posedge clk) q <= req;\n"
            "  assign rsp = q;\n"
            "endmodule\n",
            encoding="utf-8",
        )
        rc_pv = cli_main(["prove", "--rtl", str(sv), "--top", "reg_pipe", "--pkg", str(pkg), "--equiv", "--json"])
        pv_data = json.loads(capsys.readouterr().out)
        assert rc_pv == 0, pv_data
        assert pv_data["roundtrip_equiv"]["ok"], pv_data
        assert pv_data["workspace_formal"]["ok"], pv_data

    xrabi_stub = tmp_path / "xrabi"
    xrabi_stub.mkdir()
    (xrabi_stub / "ip.yaml").write_text("name: xrabi\nversion: 0.1.0\nspec: '2.0'\nkind: library\nlayer: L1\nlang: bsv\n", encoding="utf-8")
    lean_out = tmp_path / "lean_export"
    rc_exp = cli_main(["-p", str(tmp_path), "export", "demo_ip", "-f", "lean4", "-o", str(lean_out)])
    assert rc_exp == 0
    assert (lean_out / "lakefile.toml").is_file() or (lean_out / "lakefile.lean").is_file()
    assert (lean_out / "OxrLean" / "AbiLaws.lean").is_file()
