from xirang_back.asic import dangling_inputs


def test_dangling_inputs_detects_empty_and_missing():
    v = """
module sub_cell(a, b, y);
  input a;
  input [3:0] b;
  output y;
  assign y = a;
endmodule

module top(clk, y);
  input clk;
  output y;
  sub_cell u_bad (
    .a(),
    .y(y)
  );
  sub_cell u_ok (
    .a(clk),
    .b(4'h0),
    .y()
  );
endmodule
"""
    got = dangling_inputs(v, "top")
    assert "top:u_bad.a" in got
    assert "top:u_bad.b" in got
    assert all("u_ok" not in x for x in got)
    assert dangling_inputs(v, "top", ignore={"u_bad.a", "u_bad.b"}) == []
