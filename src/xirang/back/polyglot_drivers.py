"""面向 Veryl / Amaranth / Clash / CIRCT 的多语言后端驱动适配器。

遵循「只驱动、不打包」原则：探测宿主工具是否存在，存在时执行真实综合/降维并
返回构建回执；工具缺失时抛出明确 ToolError，严禁静默通过。
"""
from __future__ import annotations

from collections.abc import Sequence
import dataclasses
import pathlib
import shutil
import importlib.util
import subprocess
import sys
from typing import Any

from .tools import ToolError


@dataclasses.dataclass(frozen=True)
class _CmdDriver:
    name: str
    maturity: str
    tools: tuple[str, ...]
    hint: str

    def available(self) -> bool:
        if self.name == "amaranth":
            return importlib.util.find_spec("amaranth") is not None
        return any(shutil.which(t) is not None for t in self.tools)

    def _exe(self) -> str:
        if self.name == "amaranth":
            if importlib.util.find_spec("amaranth") is None:
                raise ToolError(f"{self.name} 驱动缺少 Python amaranth 包（{self.hint}）")
            return sys.executable
        for t in self.tools:
            if found := shutil.which(t):
                return found
        raise ToolError(f"{self.name} 驱动缺少外部工具 {list(self.tools)}（{self.hint}）")

    def elaborate(self, src_dir: pathlib.Path, out_dir: pathlib.Path,
                  extra_args: Sequence[str] = ()) -> dict[str, Any]:
        exe = self._exe()
        out_dir.mkdir(parents=True, exist_ok=True)
        cmd = self._command(exe, src_dir, out_dir, extra_args)
        proc = subprocess.run(cmd, cwd=src_dir, capture_output=True, text=True)
        if proc.returncode != 0:
            raise ToolError(f"{self.name} 构建失败 (rc={proc.returncode}): {proc.stderr or proc.stdout}")
        return {"driver": self.name, "cmd": cmd, "out": str(out_dir), "rc": proc.returncode}

    def receipt(self, src_dir: pathlib.Path, out_dir: pathlib.Path,
                extra_args: Sequence[str] = ()) -> dict[str, Any]:
        return self.elaborate(src_dir, out_dir, extra_args)

    def _command(self, exe: str, src_dir: pathlib.Path, out_dir: pathlib.Path,
                 extra_args: Sequence[str]) -> list[str]:
        if self.name == "veryl":
            return [exe, "build", *extra_args]
        if self.name == "amaranth":
            return [exe, *extra_args]
        if self.name == "clash":
            return [exe, "--verilog", "-outputdir", str(out_dir), *extra_args]
        if pathlib.Path(exe).name.startswith("firtool"):
            if "--verilog" in extra_args:
                return [exe, *extra_args]
            return [exe, "--split-verilog", "-o", str(out_dir), *extra_args]
        return [exe, "--export-verilog", "-o", str(out_dir), *extra_args]


VerylDriver = _CmdDriver("veryl", "integrated", ("veryl",), "请安装 veryl CLI")
AmaranthDriver = _CmdDriver("amaranth", "integrated", ("python3",), "请安装 Python amaranth 包")
ClashDriver = _CmdDriver("clash", "integrated", ("clash",), "请安装 clash-ghc")
CirctDriver = _CmdDriver("circt", "integrated", ("circt-opt", "firtool"), "请安装 circt-opt 或 firtool")

POLYGLOT_DRIVERS: tuple[_CmdDriver, ...] = (
    VerylDriver,
    AmaranthDriver,
    ClashDriver,
    CirctDriver,
)
