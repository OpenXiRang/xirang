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


def test_dangling_inputs_ignores_function_and_task_inputs():
    v = """
module mux_sub(in0, in1, sel, out);
  input in0;
  input in1;
  input sel;
  output out;
  function automatic mux3;
    input a;
    input b;
    input s;
    mux3 = s ? b : a;
  endfunction
  assign out = mux3(in0, in1, sel);
endmodule

module top(x, y, s, z);
  input x, y, s;
  output z;
  mux_sub u_ok (.in0(x), .in1(y), .sel(s), .out(z));
  mux_sub u_bad (.in0(x), .sel(s), .out());
endmodule
"""
    got = dangling_inputs(v, "top")
    assert got == ["top:u_bad.in1"]
