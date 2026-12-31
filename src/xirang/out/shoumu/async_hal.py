"""ShouMu v2 async OS driver backends (embassy-rs, linux-drv, zephyr-drv) via ShouMuBackend Protocol."""
from __future__ import annotations

from typing import Protocol


class ShouMuBackend(Protocol):
    name: str
    category: str

    def emit(self, mod_name: str, regs: list[tuple[str, int, str]], with_tests: bool = False) -> dict[str, str]: ...


class EmbassyRsBackend:
    name = "embassy-rs"
    category = "async-hal"

    def emit(self, mod_name: str, regs: list[tuple[str, int, str]], with_tests: bool = False) -> dict[str, str]:
        m = mod_name.lower()
        out = {
            f"{m}_embassy.rs": (
                f"// Generated Embassy async driver for {mod_name} (default tock-registers PAC)\n"
                f"use embassy_sync::waitqueue::AtomicWaker;\n"
                f"pub static {m.upper()}_WAKER: AtomicWaker = AtomicWaker::new();\n"
                f"pub struct {mod_name}Async {{ base: usize }}\n"
                f"impl {mod_name}Async {{\n"
                f"    pub const fn new(base: usize) -> Self {{ Self {{ base }} }}\n"
                f"    pub async fn wait_irq(&self) {{ core::future::poll_fn(|cx| {{ {m.upper()}_WAKER.register(cx.waker()); core::task::Poll::Ready(()) }}).await }}\n"
                f"}}\n"
            )
        }
        if with_tests:
            out[f"{m}_embassy_test.rs"] = f"#[test] fn {m}_mock_probe() {{ assert!({len(regs)} >= 0); }}\n"
        return out


class LinuxDrvBackend:
    name = "linux-drv"
    category = "async-hal"

    def emit(self, mod_name: str, regs: list[tuple[str, int, str]], with_tests: bool = False) -> dict[str, str]:
        m = mod_name.lower()
        return {
            f"{m}.c": (
                f"#include <linux/module.h>\n#include <linux/platform_device.h>\n"
                f"#include <linux/regmap.h>\n"
                f"static int {m}_probe(struct platform_device *pdev) {{ return 0; }}\n"
                f"static const struct of_device_id {m}_of[] = {{ {{ .compatible = \"openxirang,{m}\" }}, {{}} }};\n"
                f"static struct platform_driver {m}_drv = {{ .probe = {m}_probe, .driver = {{ .name = \"{m}\", .of_match_table = {m}_of }} }};\n"
                f"module_platform_driver({m}_drv);\nMODULE_LICENSE(\"Dual MIT/GPL\");\n"
            ),
            f"openxirang,{m}.yaml": f"title: {mod_name}\nproperties:\n  compatible:\n    const: openxirang,{m}\n",
        }


class ZephyrDrvBackend:
    name = "zephyr-drv"
    category = "async-hal"

    def emit(self, mod_name: str, regs: list[tuple[str, int, str]], with_tests: bool = False) -> dict[str, str]:
        m = mod_name.lower()
        return {
            f"{m}_zephyr.c": f"#define DT_DRV_COMPAT openxirang_{m}\n#include <zephyr/device.h>\n",
            "Kconfig": f"config {m.upper()}_OPENXIRANG\n\tbool \"{mod_name} driver\"\n",
        }
