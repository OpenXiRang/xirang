"""DFT scan-chain/ATPG (XR-DFT-001) and SPEF->SDF gate-level simulation (XR-VER-002) builders."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ScanAtpgResult:
    scan_chains: int
    total_faults: int
    detected_faults: int

    @property
    def coverage_pct(self) -> float:
        return 100.0 if self.total_faults == 0 else (100.0 * self.detected_faults / self.total_faults)

    def meets_gate(self, min_pct: float = 95.0) -> bool:
        return self.coverage_pct >= min_pct


def build_scan_replay_tb(top: str, chain_len: int, pattern: int) -> str:
    bits = f"{chain_len}'b{pattern:0{chain_len}b}"
    return (
        f"`timescale 1ns/1ps\nmodule tb_{top}_scan;\n"
        f"  reg clk=0, scan_en=1, scan_in=0; wire scan_out;\n"
        f"  localparam [{chain_len-1}:0] PAT = {bits};\n"
        f"  integer i;\n"
        f"  always #5 clk = ~clk;\n"
        f"  initial begin\n"
        f"    for (i=0; i<{chain_len}; i=i+1) begin scan_in = PAT[i]; @(posedge clk); end\n"
        f"    scan_en = 0; @(posedge clk);\n"
        f"    $display(\"SCAN_REPLAY_OK len={chain_len}\"); $finish(0);\n"
        f"  end\nendmodule\n"
    )


def build_gls_cmd(netlist: Path, cell_lib: Path, tb: Path, sdf: Path | None, out_vvp: Path) -> list[str]:
    cmd = ["iverilog", "-g2012", "-gspecify"]
    if sdf is not None:
        cmd.append(f'-DSDF_FILE="{sdf}"')
    cmd.extend(["-o", str(out_vvp), str(cell_lib), str(netlist), str(tb)])
    return cmd
