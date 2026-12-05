import pathlib

from xirang_core import sources
from xirang_core.when import eq_val, match_val, match_when


def test_strict_bool_vs_int():
    assert eq_val(True, True)
    assert eq_val(1, 1)
    assert not eq_val(True, 1)
    assert not eq_val(False, 0)
    assert match_val(1, [1, 2, 4])
    assert not match_val(True, [1, 2, 4])


def test_match_when_scalar_and_list():
    cond = {"threadsPerBlock": [1, 2, 4], "fpu": True}
    assert match_when(cond, {"threadsPerBlock": 2, "fpu": True})
    assert not match_when(cond, {"threadsPerBlock": 3, "fpu": True})
    assert not match_when(cond, {"threadsPerBlock": 1, "fpu": 1})
    assert match_when(cond, None)
    assert match_when(None, {"fpu": False})


def test_sources_expand_with_list_when(tmp_path: pathlib.Path):
    (tmp_path / "a.v").write_text("module a; endmodule\n", encoding="utf-8")
    (tmp_path / "b.v").write_text("module b; endmodule\n", encoding="utf-8")
    entries = [
        {"path": "a.v", "when": {"lanes": [2, 4]}},
        {"path": "b.v", "when": {"lanes": 1}},
    ]
    got2 = sources.expand(tmp_path, entries, {"lanes": 2})
    assert [f.name for f in got2.files] == ["a.v"]
    got1 = sources.expand(tmp_path, entries, {"lanes": 1})
    assert [f.name for f in got1.files] == ["b.v"]
