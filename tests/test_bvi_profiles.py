from xirang_back.sv import Port
from xirang_gen import bvi


def test_bvi_profiles_registered_and_generate_apb4():
    profs = bvi.all_profiles()
    for name in ("ahb5", "apb4", "axi4-lite", "wishbone", "tl-ul"):
        assert name in profs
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
