from types import SimpleNamespace

from xirang.solve.capability import check_capabilities


class _DummyRes:
    def __init__(self, top: str, insts: list[str]):
        self.top = top
        self._insts = insts

    def walk(self):
        return [(name, SimpleNamespace(name=name, of=name)) for name in self._insts]


def test_xr_tech_002_blocks_hard_serdes_on_pdkics55():
    pkgs = {
        "top_asic": SimpleNamespace(name="top_asic", kind="ip", ip={"target": "pdkics55"}),
        "pcie_ep": SimpleNamespace(
            name="pcie_ep", kind="ip", ip={"requires": ["tech.phy.hard_serdes"]}
        ),
        "pdkics55": SimpleNamespace(
            name="pdkics55",
            kind="target",
            ip={"provides": ["tech.sram", "tech.pad", "tech.clk", "tech.pwr", "tech.phy.oversample", "tech.phy.ddr_dfi"]},
        ),
    }
    res = _DummyRes("top_asic", ["pcie_ep"])
    findings = check_capabilities(res, pkgs, target="pdkics55")
    assert len(findings) == 1
    assert findings[0]["code"] == "XR-TECH-002"
    assert findings[0]["level"] == "error"


def test_xr_tech_002_passes_hard_serdes_on_fpgatarget():
    pkgs = {
        "top_fpga": SimpleNamespace(name="top_fpga", kind="ip", ip={"target": "fpgatarget"}),
        "pcie_ep": SimpleNamespace(
            name="pcie_ep", kind="ip", ip={"requires": ["tech.phy.hard_serdes"]}
        ),
        "fpgatarget": SimpleNamespace(
            name="fpgatarget",
            kind="target",
            ip={"provides": ["tech.sram", "tech.phy.oversample", "tech.phy.lvds_io", "tech.phy.hard_serdes", "tech.phy.ddr_dfi"]},
        ),
    }
    res = _DummyRes("top_fpga", ["pcie_ep"])
    findings = check_capabilities(res, pkgs, target="fpgatarget")
    assert findings == []
