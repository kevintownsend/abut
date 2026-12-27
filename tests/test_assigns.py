"""Nets joined by an `assign` that only gives bits another name."""

import pytest

from abut.cli import main
from abut.errors import AbutError
from abut.frontend import load_design
from abut.hierarchy import flatten
from conftest import route_to, routes

BLOCKS = """
module src (output logic [7:0] o);
    assign o = 8'd1;
endmodule
module src2 (output logic [7:0] o);
    assign o = 8'd2;
endmodule
module snk (input logic [7:0] i);
endmodule
module wide (input logic [15:0] i, output logic [7:0] y);
    assign y = i[7:0] ^ i[15:8];
endmodule
module empty ();
endmodule
module empty2 ();
endmodule
"""
# Every instance of a module that has several gets the feedthrough.
SHARED_LAYOUTS = ({"name": "src", "layout": "shared"}, {"name": "snk", "layout": "shared"})

# The example in decision 0011, with other blocks.
TOP = """module top (output logic [7:0] y);
    logic [7:0]  a, d, c_y;
    logic [15:0] c_in;
    assign c_in[7:0]  = a;
    assign c_in[15:8] = d;
    assign y = c_y;

    src   u_a (.o(a));
    empty u_b ();
    wide  u_c (.i(c_in), .y(c_y));
    src2  u_d (.o(d));
endmodule
"""


def body(text: str, ports: str = "") -> str:
    return f"module top ({ports});\n{text}\nendmodule\n"


@pytest.fixture
def design(write_sv):
    return lambda top=TOP, **files: write_sv(top=top, blocks=BLOCKS, **files)


@pytest.fixture
def nets(capsys):
    """The lines of `abut nets`: the connections, and the notes."""
    def run(sources, *args):
        assert main(["nets", "--top", "top", *args, *map(str, sources)]) == 0
        lines = capsys.readouterr().out.splitlines()
        return ([line.split() for line in lines[1:] if not line.startswith("note:")][:-1],
                [line for line in lines if line.startswith("note:")])
    return run


def fails(sources, tmp_path, match, *entries, modules=()):
    with pytest.raises(AbutError, match=match):
        route_to(sources, routes(*entries, modules=modules), tmp_path / "out")


def test_connections_are_listed(design, nets):
    found, notes = nets(design(), "--ports")
    assert found == [["a", "8", "u_a", "u_c"], ["c_y", "8", "u_c", "(port)"],
                     ["d", "8", "u_d", "u_c"]]
    assert notes == []


def test_routes_change_what_the_assign_reads(design, tmp_path):
    plan, written, _ = route_to(design(), routes(
        {"net": "a", "via": ["u_b"]}, {"net": "c_y", "via": ["u_d"], "to": ["y"]}),
        tmp_path / "out")
    assert plan.routes[0].paths == {"u_c": ["u_a", "u_b", "u_c"]}
    assert written[0].read_text() == """module top (output logic [7:0] y);
    logic [7:0]  a, d, c_y;
    logic [15:0] c_in;
    // abut: nets driven by feedthroughs
    logic [7:0] a__ft_u_b;
    logic [7:0] c_y__ft_u_d;
    assign c_in[7:0]  = a__ft_u_b;
    assign c_in[15:8] = d;
    assign y = c_y__ft_u_d;

    src   u_a (.o(a));
    empty u_b (.ft_a_in(a), .ft_a_out(a__ft_u_b));
    wide  u_c (.i(c_in), .y(c_y));
    src2  u_d (.o(d), .ft_c_y_in(c_y), .ft_c_y_out(c_y__ft_u_d));
endmodule
"""


def test_the_output_is_reported_by_name(design, tmp_path, capsys):
    path = tmp_path / "routes.toml"
    path.write_text('top = "top"\n[[route]]\nnet = "c_y"\nvia = ["u_d"]\nto = ["y"]\n')
    assert main(["plan", "-r", str(path), *map(str, design())]) == 0
    assert "c_y: u_c -> u_d -> (port y)" in capsys.readouterr().out


@pytest.mark.parametrize("joined", [
    "logic [7:0] b;\n assign b = a;",
    "wire [7:0] b = a;",
    "logic [7:0] m, b;\n assign m = a;\n assign b = m;",
    "logic [7:0] b;\n assign b[3:0] = a[3:0];\n assign b[7:4] = a[7:4];",
    "logic [7:0] b;\n assign {b[7:4], b[3:0]} = a;",
    "logic [7:0] b;\n assign b = {a[7:4], a[3:0]};",
    "logic [3:0] h, l;\n wire [7:0] b = {h, l};\n assign {h, l} = a;",
])
def test_plain_assigns(design, nets, tmp_path, joined):
    top = body(f"logic [7:0] a;\n{joined}\nsrc u_a (.o(a));\nempty u_f ();\nsnk u_b (.i(b));")
    sources = design(top)
    found, notes = nets(sources)
    assert {tuple(line[2:]) for line in found} == {("u_a", "u_b")}
    assert sum(int(line[1]) for line in found) == 8
    assert notes == []
    plan, _, routed = route_to(sources, routes({"net": "a", "via": ["u_f"]}), tmp_path / "out")
    assert plan.routes[0].paths == {"u_b": ["u_a", "u_f", "u_b"]}
    flat = flatten(routed)
    reaches = [n for n in flat.nets.values() if any(c.instance == "u_b" for c in n.sinks)]
    assert {c.instance for n in reaches for c in n.drivers} == {"u_f"}


@pytest.mark.parametrize("joined", [
    "logic [7:0] a;\n wire [7:0]\n b = a;",
    "wire [7:0] a,\n b = a;",
    "logic [7:0] a, b, c;\n assign c = 8'd0,\n b = a;",
    "logic [7:0] a; logic [7:0] b; assign b = a;",
])
def test_new_nets_are_declared_before_the_statement(design, tmp_path, joined):
    top = body(f"{joined}\nsrc u_a (.o(a));\nempty u_f ();\nsnk u_b (.i(b));")
    # Reading the output again fails if a net is used before its declaration.
    _, written, routed = route_to(design(top), routes({"net": "a", "via": ["u_f"]}),
                                  tmp_path / "out")
    assert "b = a__ft_u_f;" in written[0].read_text()
    assert [d.instance for d in routed.nets["a__ft_u_f"].drivers] == ["u_f"]


@pytest.mark.parametrize("joined", [
    "logic [7:0] b;\n assign b = ~a;",
    "logic [7:0] b;\n assign #1 b = a;",
    "wire [7:0] #1 b = a;",
    "logic [7:0] b;\n assign b = {4'd0, ~a[3:0]};",
    "logic [7:0] b;\n assign b = {4'd0, a[3:0] & 4'd3};",
    "logic [15:0] c;\n wire [7:0] b = c[7:0];\n assign c = {{2{a[3:0]}}, 8'd0};",
    "logic [7:0] b;\n always_comb b = a;",
    "logic [7:0] b = a;",
    "logic [7:0] b;\n assign b = 8'(a[3:0]);",
])
def test_other_assigns_are_logic(design, nets, joined):
    top = body(f"logic [7:0] a;\n{joined}\nsrc u_a (.o(a));\nsnk u_b (.i(b));")
    found, notes = nets(design(top))
    assert found == []
    assert "goes to logic or a generate block" in notes[0]


def test_a_part_with_other_bits(design, tmp_path):
    """The routed bits are only a part of the source, and land elsewhere in the copy."""
    top = body("""logic [15:0] a;
    logic [15:0] b;
    assign b = {a[7:0], a[15:8]};
    src   u_a (.o(a[7:0]));
    src   u_c (.o(a[15:8]));
    empty u_f ();
    snk   u_h (.i(b[15:8]));
    snk   u_l (.i(b[7:0]));""")
    plan, written, _ = route_to(design(top), routes({"net": "a[7:0]", "via": ["u_f"]}),
                                tmp_path / "out")
    assert plan.routes[0].paths == {"u_h": ["u_a", "u_f", "u_h"]}
    assert "assign b = {a__ft_u_f[7:0], a[15:8]};" in written[0].read_text()


JOINED = """localparam logic [2:0] ID = 3'd5;
    logic [7:0] a, b;
    logic [15:0] v;
    assign v = {ID, a[7:4], {2{1'b0}}, b[2:0], a[3:0]};
    src   u_a (.o(a));
    src   u_b (.o(b));
    empty u_f ();
    wide  u_c (.i(v), .y());"""


def test_constants_among_the_nets(design, nets, tmp_path):
    """As when interrupts are joined into a vector whose first bit is not used."""
    sources = design(body(JOINED))
    found, notes = nets(sources)
    assert found == [["a[3:0]", "4", "u_a", "u_c"], ["a[7:4]", "4", "u_a", "u_c"],
                     ["b[2:0]", "3", "u_b", "u_c"]]
    assert notes == []
    plan, written, _ = route_to(sources, routes({"net": "a", "via": ["u_f"]}), tmp_path / "out")
    assert plan.routes[0].paths == {"u_c": ["u_a", "u_f", "u_c"]}
    assert "assign v = {ID, a__ft_u_f[7:4], {2{1'b0}}, b[2:0], a__ft_u_f[3:0]};" in (
        written[0].read_text())
    fails(sources, tmp_path, r"name at the driver, `a\[7:4\]` or `b\[2:0\]` or `a\[3:0\]`$",
          {"net": "v", "via": ["u_f"]})
    fails(sources, tmp_path, "has 0 instance drivers", {"net": "v[8:7]", "via": ["u_f"]})


def test_only_constants_is_logic(design):
    top = body("logic [7:0] b;\nassign b = {4'd1, 4'd2};\nsnk u_b (.i(b));")
    found = load_design(design(top), "top")
    assert found.copies == {}
    assert found.nets["b"].other_drivers


def test_constants_in_a_wrapper(design, nets, tmp_path):
    wrap = """module wrap (output logic [15:0] o);
    logic [7:0] n;
    assign o = {n, 8'd3};
    src   u_out (.o(n));
    empty u_f ();
endmodule
"""
    top = body("logic [15:0] v;\nwrap u_w (.o(v));\nsnk u_c (.i(v[15:8]));")
    sources = design(top, wrap=wrap)
    found, _ = nets(sources, "--open", "wrap")
    assert [line[1:] for line in found] == [["8", "u_w.u_out", "u_c"]]
    plan, _, _ = route_to(sources, routes({"net": "v[15:8]", "via": ["u_w.u_f"]}),
                          tmp_path / "out")
    assert plan.routes[0].paths == {"u_c": ["u_w.u_out", "u_w.u_f", "u_c"]}


def test_the_name_of_the_copy_is_an_error(design, tmp_path):
    fails(design(), tmp_path, r"`c_in\[7:0\]` is a copy .* the name at the driver, `a`",
          {"net": "c_in[7:0]", "via": ["u_b"]})


SHARED = """logic [7:0] a, b;
    assign b = a;
    src   u_a (.o(a));
    empty u_f ();
    empty2 u_g ();
    snk   u_1 (.i(b));
    snk   u_2 (.i(b));
    snk   u_3 (.i(a));"""


def test_readers_of_a_copy_move_together(design, tmp_path):
    sources = design(body(SHARED))
    fails(sources, tmp_path, r"reaches u_1 through the assign at top.sv:3, which u_2 also",
          {"net": "a", "via": ["u_f"], "to": ["u_1"]})
    fails(sources, tmp_path, "cannot take different paths",
          {"net": "a", "via": ["u_f"], "to": ["u_1"]},
          {"net": "a", "via": ["u_g"], "to": ["u_2"]})
    plan, written, _ = route_to(sources, routes(
        {"net": "a", "via": ["u_f"], "to": ["u_1", "u_2"]}), tmp_path / "out")
    assert set(plan.routes[0].paths) == {"u_1", "u_2"}
    text = written[0].read_text()
    assert "assign b = a__ft_u_f;" in text and ".i(a)" in text


def test_a_reader_of_the_source_has_its_own_route(design, tmp_path):
    plan, written, _ = route_to(design(body(SHARED)), routes(
        {"net": "a", "via": ["u_f"], "to": ["u_3"]}), tmp_path / "out")
    assert set(plan.routes[0].paths) == {"u_3"}
    assert "assign b = a;" in written[0].read_text()


def test_logic_that_reads_the_copy(design, tmp_path):
    top = body(SHARED.replace("snk   u_2 (.i(b));", "wire p = ^b;"))
    fails(design(top), tmp_path, r"which top.sv:8 also gets it from",
          {"net": "a", "via": ["u_f"], "to": ["u_1"]})


def test_passing_on_a_copy(design, tmp_path):
    """The copy can have other readers, as long as it does not have to move."""
    plan, written, _ = route_to(design(body(SHARED)), routes(
        {"net": "a", "via": ["u_1"], "to": ["u_3"]}, modules=SHARED_LAYOUTS), tmp_path / "first")
    text = written[0].read_text()
    assert "assign b = a;" in text and "u_2 (.i(b)" in text and "u_3 (.i(a__ft_u_1)" in text
    assert plan.routes[0].paths["u_3"] == ["u_a", "u_1", "u_3"]
    fails(design(body(SHARED)), tmp_path, "which u_2 also gets it from",
          {"net": "a", "via": ["u_f", "u_1"], "to": ["u_3"]}, modules=SHARED_LAYOUTS)
    top = body(SHARED.replace("snk   u_2 (.i(b));", ""))
    plan, _, _ = route_to(design(top), routes(
        {"net": "a", "via": ["u_f", "u_1"], "to": ["u_3"]},
        modules=SHARED_LAYOUTS), tmp_path / "out")
    assert plan.routes[0].paths["u_3"] == ["u_a", "u_f", "u_1", "u_3"]


def test_input_straight_to_an_output(design, nets, tmp_path):
    top = body("assign y = x;\nempty u_f ();", "input logic [7:0] x, output logic [7:0] y")
    sources = design(top)
    assert nets(sources, "--ports")[0] == [["x", "8", "(port)", "(port)"]]
    plan, written, _ = route_to(sources, routes({"net": "x", "via": ["u_f"], "to": ["y"]}),
                                tmp_path / "out")
    assert len(plan.feedthroughs) == 1
    text = written[0].read_text()
    assert "assign y = x__ft_u_f;" in text and ".ft_x_in(x), .ft_x_out(x__ft_u_f)" in text


def test_registers_and_parts_in_different_cycles(design, tmp_path):
    clocked = "module reg8 (input logic clk);\nendmodule\n"
    top = TOP.replace("top (", "top (input logic clk, ").replace(
        "empty u_b ();", "reg8  u_b (.clk(clk));")
    sources = design(top, clocked=clocked)
    entry = {"net": "a", "via": ["u_b"], "registers": 1}
    module = {"name": "reg8", "clock": "clk"}
    plan, _, _ = route_to(sources, routes(entry, modules=(module,)), tmp_path / "out")
    assert plan.routes[0].latency == {"u_c": 1}
    assert plan.warnings == [
        "u_c reads parts of `c_in` in different cycles: c_in[7:0] after 1, c_in[15:8] after 0"]
    with pytest.raises(AbutError, match="u_c"):
        route_to(sources, routes(entry, modules=(module,), aligned=(["a", "d"],)),
                 tmp_path / "out2")


WRAP = """module wrap (input logic [7:0] i, output logic [7:0] o, output logic [7:0] p);
    logic [7:0] in_copy, out_net;
    assign in_copy = i;
    assign o = out_net;
    assign p = i;
    snk   u_in (.i(in_copy));
    empty u_f ();
    src   u_out (.o(out_net));
endmodule
"""
WRAPPED = body("""logic [7:0] a, b, c;
    src  u_a (.o(a));
    wrap u_w (.i(a), .o(b), .p(c));
    snk  u_b (.i(b));
    snk  u_c (.i(c));""")


def test_assigns_in_a_wrapper(design, nets, tmp_path):
    sources = design(WRAPPED, wrap=WRAP)
    found, _ = nets(sources, "--open", "wrap")
    assert ["a", "8", "u_a", "u_w.u_in"] in found
    assert ["b", "8", "u_w.u_out", "u_b"] in found
    plan, _, routed = route_to(sources, routes(
        {"net": "b", "via": ["u_w.u_f"]}), tmp_path / "out")
    assert plan.routes[0].paths == {"u_b": ["u_w.u_out", "u_w.u_f", "u_b"]}
    (net,) = [n for n in flatten(routed).nets.values()
              if any(c.instance == "u_b" for c in n.sinks)]
    assert [d.instance for d in net.drivers] == ["u_w.u_f"]


def test_crossing_a_wrapper_by_an_assign_stops(design, tmp_path):
    fails(design(WRAPPED, wrap=WRAP), tmp_path, "u_w",
          {"net": "c", "via": ["u_w.u_f"], "to": ["u_c"]})


def test_an_assign_from_a_macro(design, tmp_path):
    top = "`define JOIN(x, y) assign x = y;\n" + body(
        "logic [7:0] a, b;\n`JOIN(b, a)\nsrc u_a (.o(a));\nempty u_f ();\nsnk u_b (.i(b));")
    fails(design(top), tmp_path, "the assign at top.sv:4", {"net": "a", "via": ["u_f"]})


def test_assigns_in_a_circle(design):
    """Neither net has a source, so the last `assign` is logic."""
    top = body("wire [7:0] a, b;\nassign a = b;\nassign b = a;\nsnk u_b (.i(b));")
    assert len(load_design(design(top), "top").copies) == 1


def test_a_copy_with_another_driver(design, tmp_path):
    top = body("wire [7:0] a, b;\nassign b = a;\nsrc u_a (.o(a));\nsrc u_z (.o(b));\n"
               "empty u_f ();\nsnk u_b (.i(b));")
    fails(design(top), tmp_path, "which u_z also drives", {"net": "a", "via": ["u_f"]})
