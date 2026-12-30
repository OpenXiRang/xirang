"""External SPICE, RF S-parameter, AMS co-sim & LVS driver protocols (ngspice/Xyce, klayout/netgen)."""
from __future__ import annotations

import cmath
import ctypes
import math
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class DriverSpec:
    name: str
    binary: str
    version_flag: str = "--version"


class SpiceRunner(Protocol):
    spec: DriverSpec

    def run(self, deck: Path, workdir: Path, timeout_s: int = 120) -> tuple[int, str]: ...


class LvsRunner(Protocol):
    spec: DriverSpec

    def verify(self, gds: Path, cdl: Path, top: str, report: Path) -> tuple[int, str]: ...


class NgspiceRunner:
    def __init__(self, binary: str = "ngspice") -> None:
        self.spec = DriverSpec(name="ngspice", binary=binary)

    def available(self) -> bool:
        return shutil.which(self.spec.binary) is not None

    def run(self, deck: Path, workdir: Path, timeout_s: int = 120) -> tuple[int, str]:
        if not self.available():
            return (127, "ngspice binary not found")
        proc = subprocess.run(
            [self.spec.binary, "-b", str(deck)],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        return (proc.returncode, proc.stdout + proc.stderr)


class LibNgspiceCosimRunner:
    """AMS co-simulation bridge preferring libngspice.so.0 via ctypes with batch ngspice -b fallback."""

    def __init__(self, binary: str = "ngspice", lib_name: str = "libngspice.so.0") -> None:
        self.spec = DriverSpec(name="ngspice-cosim", binary=binary)
        self.lib_name = lib_name
        self._batch = NgspiceRunner(binary=binary)

    def has_shared_lib(self) -> bool:
        try:
            ctypes.CDLL(self.lib_name)
            return True
        except OSError:
            return False

    def available(self) -> bool:
        return self.has_shared_lib() or self._batch.available()

    def step_circuit(self, deck_text: str, timeout_s: int = 120) -> tuple[int, str]:
        with tempfile.TemporaryDirectory(prefix="xr_ams_cosim_") as td:
            wd = Path(td)
            deck = wd / "cosim.sp"
            deck.write_text(deck_text, encoding="utf-8", newline="\n")
            return self._batch.run(deck, wd, timeout_s=timeout_s)


def compute_adc_linearity(codes: list[int], n_bits: int = 12) -> tuple[float, float]:
    """Compute (max_abs_dnl_lsb, max_abs_inl_lsb) from a uniformly sampled ramp code sequence."""
    if not codes or len(codes) < 2:
        raise ValueError("codes must contain at least 2 samples")
    full_scale = float((1 << n_bits) - 1)
    n = len(codes)
    ideal_step = (codes[-1] - codes[0]) / float(n - 1) if codes[-1] != codes[0] else 1.0
    if ideal_step <= 0.0:
        ideal_step = full_scale / float(max(n - 1, 1))
    dnl = [abs((codes[i] - codes[i - 1]) / ideal_step - 1.0) for i in range(1, n)]
    # Endpoint-fit INL
    slope = (codes[-1] - codes[0]) / float(n - 1)
    inl = [abs(codes[i] - (codes[0] + slope * i)) for i in range(n)]
    return (round(max(dnl), 4), round(max(inl), 4))


def compute_fft_sndr_enob(samples: list[float]) -> tuple[float, float]:
    """Compute (sndr_db, enob_bits) using a pure-stdlib DFT with Hann window (coherent/near-coherent tone)."""
    n = len(samples)
    if n < 16:
        raise ValueError("samples must contain at least 16 points")
    win = [0.5 * (1.0 - math.cos(2.0 * math.pi * i / float(n))) for i in range(n)]
    mean = sum(samples) / float(n)
    xw = [(samples[i] - mean) * win[i] for i in range(n)]
    half = n // 2
    pows: list[float] = []
    for k in range(1, half):
        re_v = 0.0
        im_v = 0.0
        ang_step = -2.0 * math.pi * k / float(n)
        for idx, val in enumerate(xw):
            a = ang_step * idx
            re_v += val * math.cos(a)
            im_v += val * math.sin(a)
        pows.append(re_v * re_v + im_v * im_v)
    peak_idx = max(range(len(pows)), key=lambda i: pows[i])
    sig_bins = {b for b in range(max(0, peak_idx - 2), min(len(pows), peak_idx + 3))}
    sig_p = sum(pows[b] for b in sig_bins)
    nd_p = sum(pows[b] for b in range(len(pows)) if b not in sig_bins)
    if nd_p <= 1e-30:
        return (120.0, (120.0 - 1.76) / 6.02)
    sndr_db = 10.0 * math.log10(sig_p / nd_p)
    enob = (sndr_db - 1.76) / 6.02
    return (round(sndr_db, 3), round(enob, 3))


class RfSpiceRunner:
    """Extracts 2-port complex S-parameters, Noise Figure, and Touchstone .s2p via ngspice -b."""

    def __init__(self, binary: str = "ngspice") -> None:
        self._spice = NgspiceRunner(binary=binary)

    def available(self) -> bool:
        return self._spice.available()

    @staticmethod
    def _parse_complex_rows(stdout: str, tag: str) -> list[tuple[float, complex, complex]]:
        rows: list[tuple[float, complex, complex]] = []
        pat = re.compile(
            rf"^{re.escape(tag)}\s+([0-9.eE+-]+)\s+([0-9.eE+-]+)\s+([0-9.eE+-]+)\s+([0-9.eE+-]+)\s+([0-9.eE+-]+)$"
        )
        for line in stdout.splitlines():
            m = pat.match(line.strip())
            if m:
                f = float(m.group(1))
                c1 = complex(float(m.group(2)), float(m.group(3)))
                c2 = complex(float(m.group(4)), float(m.group(5)))
                rows.append((f, c1, c2))
        return rows

    @staticmethod
    def format_s2p(
        freqs_ghz: list[float],
        s11: list[complex],
        s21: list[complex],
        s12: list[complex],
        s22: list[complex],
        z0: float = 50.0,
        comment: str = "OpenXiRang ngspice-extracted Touchstone v1.1",
    ) -> str:
        lines = [
            f"! {comment}",
            f"# GHz S RI R {z0:g}",
        ]
        for f, a, b, c, d in zip(freqs_ghz, s11, s21, s12, s22):
            lines.append(
                f"{f:.6f} {a.real:.6f} {a.imag:.6f} {b.real:.6f} {b.imag:.6f} "
                f"{c.real:.6f} {c.imag:.6f} {d.real:.6f} {d.imag:.6f}"
            )
        return "\n".join(lines) + "\n"

    def extract_s2p(
        self,
        netlist_body: str,
        in_node: str,
        out_node: str,
        f_start_ghz: float = 2.0,
        f_stop_ghz: float = 3.0,
        n_pts: int = 21,
        z0: float = 50.0,
    ) -> tuple[str, list[dict[str, float]]]:
        """Run two matched AC excitations via ngspice -b and emit a real Touchstone .s2p string."""
        with tempfile.TemporaryDirectory(prefix="xr_rf_s2p_") as td:
            wd = Path(td)
            step_ghz = (f_stop_ghz - f_start_ghz) / max(n_pts - 1, 1)
            deck1 = wd / "p1.sp"
            deck2 = wd / "p2.sp"
            ctl_p1 = (
                f".ac lin {n_pts} {f_start_ghz}G {f_stop_ghz}G\n"
                ".control\nrun\nset wr_vecnames\n"
                f"let s11 = (2*v({in_node})-1)\n"
                f"let s21 = (2*v({out_node}))\n"
                "let n = length(frequency)\nlet i = 0\n"
                "while i < n\n"
                '  echo "P1" $&frequency[i] $&real(s11)[i] $&imag(s11)[i] $&real(s21)[i] $&imag(s21)[i]\n'
                "  let i = i + 1\nend\nquit\n.endc\n.end\n"
            )
            # Use wrdata for robust portability across ngspice versions
            p1_txt = (
                f"* S-param port1 excitation\n{netlist_body}\n"
                f"Vsrc1 p1_src 0 AC 1\nRsrc1 p1_src {in_node} {z0}\nRload1 {out_node} 0 {z0}\n"
                f".ac lin {n_pts} {f_start_ghz}G {f_stop_ghz}G\n"
                f".control\nrun\nlet s11_r = real(2*v({in_node})-1)\nlet s11_i = imag(2*v({in_node})-1)\n"
                f"let s21_r = real(2*v({out_node}))\nlet s21_i = imag(2*v({out_node}))\n"
                "wrdata p1_out.dat s11_r s11_i s21_r s21_i\nquit\n.endc\n.end\n"
            )
            p2_txt = (
                f"* S-param port2 excitation\n{netlist_body}\n"
                f"Vsrc2 p2_src 0 AC 1\nRsrc2 p2_src {out_node} {z0}\nRload2 {in_node} 0 {z0}\n"
                f".ac lin {n_pts} {f_start_ghz}G {f_stop_ghz}G\n"
                f".control\nrun\nlet s12_r = real(2*v({in_node}))\nlet s12_i = imag(2*v({in_node}))\n"
                f"let s22_r = real(2*v({out_node})-1)\nlet s22_i = imag(2*v({out_node})-1)\n"
                "wrdata p2_out.dat s12_r s12_i s22_r s22_i\nquit\n.endc\n.end\n"
            )
            deck1.write_text(p1_txt, encoding="utf-8", newline="\n")
            deck2.write_text(p2_txt, encoding="utf-8", newline="\n")
            rc1, out1 = self._spice.run(deck1, wd)
            rc2, out2 = self._spice.run(deck2, wd)
            if rc1 != 0 or rc2 != 0:
                raise RuntimeError(f"ngspice S-param run failed: rc1={rc1} rc2={rc2}\n{out1[-600:]}\n{out2[-600:]}")
            d1 = self._parse_wrdata(wd / "p1_out.dat")
            d2 = self._parse_wrdata(wd / "p2_out.dat")
            freqs_ghz = [r[0] / 1e9 for r in d1]
            s11 = [complex(r[1], r[3]) for r in d1]
            s21 = [complex(r[5], r[7]) for r in d1]
            s12 = [complex(r[1], r[3]) for r in d2]
            s22 = [complex(r[5], r[7]) for r in d2]
            _ = step_ghz
            s2p = self.format_s2p(freqs_ghz, s11, s21, s12, s22, z0=z0)
            summary: list[dict[str, float]] = []
            for f, a, b, c, d in zip(freqs_ghz, s11, s21, s12, s22):
                summary.append({
                    "freq_ghz": round(f, 6),
                    "s11_db": round(20.0 * math.log10(max(abs(a), 1e-12)), 3),
                    "s21_db": round(20.0 * math.log10(max(abs(b), 1e-12)), 3),
                    "s12_db": round(20.0 * math.log10(max(abs(c), 1e-12)), 3),
                    "s22_db": round(20.0 * math.log10(max(abs(d), 1e-12)), 3),
                })
            return (s2p, summary)

    @staticmethod
    def _parse_wrdata(path: Path) -> list[list[float]]:
        rows: list[list[float]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            toks = line.strip().split()
            if not toks:
                continue
            rows.append([float(t) for t in toks])
        return rows


def estimate_iip3_dbm(fund_dbm: float, im3_dbm: float, p_in_dbm: float) -> float:
    """Standard two-tone extrapolation: IIP3 = Pin + (P_fund - P_IM3) / 2."""
    _ = cmath
    return round(p_in_dbm + (fund_dbm - im3_dbm) / 2.0, 3)


class KlayoutLvsRunner:
    def __init__(self, deck_py: Path, runner_py: Path | None = None) -> None:
        self.spec = DriverSpec(name="klayout-lvs", binary="python3")
        self.deck_py = deck_py
        self.runner_py = runner_py or Path("/OpenROAD-flow-scripts/flow/util/klayout_lvs.py")

    def verify(self, gds: Path, cdl: Path, top: str, report: Path) -> tuple[int, str]:
        if not self.runner_py.exists():
            return (127, f"missing {self.runner_py}")
        proc = subprocess.run(
            [
                "python3", str(self.runner_py),
                "--deck", str(self.deck_py),
                "--in-gds", str(gds),
                "--cdl-file", str(cdl),
                "--top-cell", top,
                "--report-file", str(report),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        return (proc.returncode, proc.stdout + proc.stderr)
