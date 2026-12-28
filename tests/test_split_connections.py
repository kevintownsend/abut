"""Routes that carry only some of the bits a connection reads, which becomes a concatenation."""

import re

import pytest

from abut.cli import main
from abut.errors import AbutError
from abut.parts import NetType, Part
from conftest import route_to, routes

BLOCKS = """
package p;
    typedef enum logic [1:0] {IDLE, BUSY, DONE} state_t;
    typedef struct packed {state_t state; logic [3:0] data;} req_t;
    typedef struct {logic [1:0] a; logic [1:0] b;} loose_t;
endpackage
module two (output logic [1:0] o); assign o = '0; endmodule
module four (output logic [3:0] o); assign o = '0; endmodule
module fsm (output p::state_t o); assign o = p::IDLE; endmodule
module sgn (output logic signed [3:0] o); assign o = '0; endmodule
module bit1 (output logic o); assign o = '0; endmodule
module all (input logic [7:0] i); endmodule
module wide (input logic signed [15:0] i); endmodule
module struct_sink (input p::req_t i); endmodule
module enum_sink (input p::state_t i); endmodule
module loose_sink (input p::loose_t i); endmodule
module f (); endmodule
module g (); endmodule
"""
# Four elements with drivers of their own, that u_h reads together.
ALERTS = """
    logic [3:0][1:0] a;
    two u_0 (.o(a[0]));
    two u_1 (.o(a[1]));
    two u_2 (.o(a[2]));
    two u_3 (.o(a[3]));
    f   u_f ();
    g   u_g ();
"""
SINK = "    all u_h (.i(a));\n"


@pytest.fixture
def design(write_sv):
    def write(body: str, ports: str = "", **files: str):
        return write_sv(blocks=BLOCKS, top=f"module top ({ports});\n{body}\nendmodule\n", **files)
    return write


def text_of(written, name: str = "top") -> str:
    text = next(p for p in written if p.name == f"{name}.sv").read_text()
    return re.sub(r"\s+", " ", text)


def error(sources, spec, tmp_path, match):
    with pytest.raises(AbutError, match=match):
        route_to(sources, spec, tmp_path / "out")


def route(net: str, *via: str, **more) -> dict:
    return {"net": net, "via": list(via or ["u_f"]), **more}


@pytest.mark.parametrize(("entries", "expected"), [
    ([route("a[1]")], "{a[3:2], a__ft_u_f[1], a[0]}"),
    ([route("a[0]")], "{a[3:1], a__ft_u_f[0]}"),
    ([route("a[1]"), route("a[2]")], "{a[3], a__ft_u_f[2:1], a[0]}"),
    ([route("a[1]"), route("a[2]", "u_g")], "{a[3], a__ft_u_g[2], a__ft_u_f[1], a[0]}"),
    ([route("a[1]", "u_f", "u_g"), route("a[3]")],
     "{a__ft_u_f[3], a[2], a__ft_u_g[1], a[0]}"),
    # Everything goes the same way, so one net has all of it.
    ([route(f"a[{i}]") for i in range(4)], "a__ft_u_f"),
])
def test_elements_with_their_own_drivers(design, tmp_path, entries, expected):
    plan, written, _ = route_to(design(ALERTS + SINK), routes(*entries), tmp_path / "out")
    assert f"u_h (.i({expected}));" in text_of(written)
    assert all(r.paths["u_h"][-2] in ("u_f", "u_g") for r in plan.routes)


@pytest.mark.parametrize(("connection", "expected"), [
    (".i(a[3:0])", ".i({a[3:2], a__ft_u_f[1], a[0]})"),
    (".i(a[W-1:0])", ".i({a[3:2], a__ft_u_f[1], a[0]})"),
    (".i({a[2:1], a[3], a[0]})", ".i({{a[2], a__ft_u_f[1]}, a[3], a[0]})"),
    (".i(8'(a))", ".i(8'({a[3:2], a__ft_u_f[1], a[0]}))"),
])
def test_ways_to_write_the_connection(design, tmp_path, connection, expected):
    body = "localparam int W = 4;" + ALERTS + SINK.replace(".i(a)", connection)
    _, written, _ = route_to(design(body), routes(route("a[1]")), tmp_path / "out")
    assert expected in text_of(written)


@pytest.mark.parametrize(("connection", "expected"), [(".i", ".i({"), (".*", ".*, .i({")])
def test_implicit_connections(design, tmp_path, connection, expected):
    body = re.sub(r"\ba\b", "i", ALERTS) + SINK.replace(".i(a)", connection)
    _, written, _ = route_to(design(body), routes(route("i[1]")), tmp_path / "out")
    assert f"{expected}i[3:2], i__ft_u_f[1], i[0]}})" in text_of(written)


REQ = """
    p::req_t r;
    fsm  u_s (.o(r.state));
    four u_d (.o(r.data));
    f    u_f ();
    struct_sink u_h (.i(r));
"""


@pytest.mark.parametrize(("net", "expected"), [
    ("r.state", "{r__ft_u_f.state, r.data}"), ("r.data", "{r.state, r__ft_u_f.data}")])
def test_struct(design, tmp_path, net, expected):
    _, written, _ = route_to(design(REQ), routes(route(net)), tmp_path / "out")
    assert f"u_h (.i({expected}));" in text_of(written)


def test_enum_needs_a_cast(design, tmp_path):
    body = """
    p::state_t s;
    bit1 u_0 (.o(s[0]));
    bit1 u_1 (.o(s[1]));
    f    u_f ();
    enum_sink u_h (.i(s));
    """
    _, written, _ = route_to(design(body), routes(route("s[1]")), tmp_path / "out")
    assert "u_h (.i(p::state_t'({s__ft_u_f[1], s[0]})));" in text_of(written)
    body = body.replace("p::state_t s;", "p::req_t s;").replace("(s", "(s.state")
    error(design(body), routes(route("s.state[1]")), tmp_path, "it is an enum in another type")


def test_connections_that_cannot_be_split(design, tmp_path, capsys):
    body = """
    logic signed [7:0] n;
    four u_0 (.o(n[3:0]));
    four u_1 (.o(n[7:4]));
    f    u_f ();
    wide u_h (.i(n));
    """
    match = r"u_h.i also reads other bits, as `n`, and abut cannot split that, because it is signed"
    error(design(body), routes(route("n[3:0]")), tmp_path, match)
    assert main(["nets", "--top", "top", *map(str, design(body))]) == 0
    assert "n[3:0] cannot take a feedthrough to u_h, which reads it as part of `n`: abut cannot " \
        "split that, because it is signed, and the port is wider" in capsys.readouterr().out
    # The port is not wider here.
    body = body.replace("wide", "all")
    _, written, _ = route_to(design(body), routes(route("n[3:0]")), tmp_path / "out")
    assert ".i({n[7:4], n__ft_u_f[3:0]})" in text_of(written)

    body = """
    p::loose_t n;
    two u_0 (.o(n.a));
    two u_1 (.o(n.b));
    f   u_f ();
    loose_sink u_h (.i(n));
    """
    error(design(body), routes(route("n.a")), tmp_path, "it is an unpacked array or struct")


def test_connection_written_by_a_macro(design, tmp_path):
    body = "`define ALL a\n" + ALERTS + SINK.replace(".i(a)", ".i(`ALL)")
    error(design(body), routes(route("a[1]")), tmp_path, "u_h.i must be edited, but its text")


def test_long_connections_have_a_line_for_each_piece(design, tmp_path):
    body = ALERTS.replace(" a;", " a_name_that_is_long;").replace("(a[", "(a_name_that_is_long[")
    body += "    all u_h (.i(a_name_that_is_long));\n"
    spec = routes(route("a_name_that_is_long[1]"), route("a_name_that_is_long[3]"))
    _, written, _ = route_to(design(body), spec, tmp_path / "out")
    text = next(p for p in written if p.name == "top.sv").read_text()
    assert """    all u_h (.i({
        a_name_that_is_long__ft_u_f[3],
        a_name_that_is_long[2],
        a_name_that_is_long__ft_u_f[1],
        a_name_that_is_long[0]
    }));
""" in text


def test_report(design, tmp_path, capsys):
    file = tmp_path / "routes.toml"

    def plan(*nets: str) -> str:
        file.write_text('top = "top"\n' + "".join(
            f'[[route]]\nnet = "{net}"\nvia = ["{via}"]\n' for net, via in nets))
        assert main(["plan", "-r", str(file), *map(str, design(ALERTS + SINK))]) == 0
        return capsys.readouterr().out
    assert "  u_h.i: a[0], a[3:2] have no route\n" in plan(("a[1]", "u_f"))
    assert "  u_h.i: a[3:1] has no route\n" in plan(("a[0]", "u_f"))
    assert "no route" not in plan(*((f"a[{i}]", "u_f" if i % 2 else "u_g") for i in range(4)))


def test_routes_that_share_bits(design, tmp_path):
    body = "logic [7:0] a;\nfour u_0 (.o(a[3:0]));\nfour u_1 (.o(a[7:4]));\nf u_f ();\ng u_g ();\n"
    spec = routes(route("a[3:0]"), route("a[1:0]", "u_g"))
    error(design(body + SINK), spec, tmp_path, "another route already goes to u_h.i")


def test_parts_in_different_cycles(design, tmp_path):
    clocked = "module r (input logic clk); endmodule\n"
    body = ALERTS.replace("f   u_f ()", "r   u_f (.clk(clk))") + SINK
    sources = design(body, "input logic clk", clocked=clocked)
    clock = {"name": "r", "clock": "clk"}
    plan, _, _ = route_to(sources, routes(route("a[1]", registers=1), modules=(clock,)),
                          tmp_path / "out")
    assert plan.warnings == ["u_h reads parts of `a` in different cycles: "
                             "a[1] after 1, a[0] after 0, a[2] after 0, a[3] after 0"]
    error(sources, routes(route("a[1]", registers=1), modules=(clock,),
                          aligned=(["a[1]", "a[2]"],)), tmp_path, "different numbers of added")


def test_readers_that_move_with_the_driver_of_an_output(design, tmp_path):
    body = """
    four u_0 (.o(y[3:0]));
    four u_1 (.o(y[7:4]));
    f    u_f ();
    all  u_h (.i(y));
    """
    spec = routes(route("y[3:0]", to=["y"]))
    _, written, _ = route_to(design(body, "output logic [7:0] y"), spec, tmp_path / "out")
    text = text_of(written)
    assert "u_0 (.o(y__ft_u_0[3:0]))" in text and ".ft_y_3_0_out(y[3:0])" in text
    assert "u_h (.i({y[7:4], y__ft_u_0[3:0]}))" in text


def test_plain_assigns(design, tmp_path):
    body = ALERTS + """
    logic [7:0] b;
    wire  [7:0] c = {a[0], a[3:1]};
    assign b = a;
    all u_h (.i(b));
    all u_k (.i(c));
    """
    plan, written, _ = route_to(design(body), routes(route("a[1]"), modules=(
        {"name": "all", "layout": "shared"},)), tmp_path / "out")
    text = text_of(written)
    assert "assign b = {a[3:2], a__ft_u_f[1], a[0]};" in text
    assert "c = {a[0], {a[3:2], a__ft_u_f[1]}};" in text
    assert plan.routes[0].paths == {x: ["u_1", "u_f", x] for x in ("u_h", "u_k")}


CLUSTER = """
module cluster (input logic [7:0] all_i);
    f2  u_l ();
    all u_i (.i(all_i));
endmodule
module f2 (); endmodule
"""


def test_whole_bus_beyond_the_exit_of_a_wrapper(design, tmp_path):
    """The new output has only the routed bits, and no select."""
    body = ALERTS + "    cluster u_cl (.all_i(a));\n    all u_h (.i(a));\n"
    spec = routes(route("a[1]", "u_cl.u_l", to=["u_cl.u_i", "u_h"]),
                  modules=({"name": "all", "layout": "shared"},))
    _, written, _ = route_to(design(body, cluster=CLUSTER), spec, tmp_path / "out")
    assert "u_i (.i({all_i[7:4], ft_a_1_out, all_i[1:0]}))" in text_of(written, "cluster")
    text = text_of(written)
    assert "u_h (.i({a[3:2], a__ft_u_cl[1], a[0]}))" in text
    assert "u_cl (.all_i(a), .ft_a_1_out(a__ft_u_cl[1]))" in text


def test_selects_of_bits_that_cross_elements_and_fields():
    bit = NetType(1)
    byte = NetType(8, bounds=(7, 0), element=bit)
    array = NetType(32, bounds=(0, 3), element=byte)
    both = NetType(40, fields=(("head", 32, byte), ("rest", 0, array)))
    assert [s for s, _ in array.split(Part(4, 24))] == ["[0][3:0]", "[1:2]", "[3][7:4]"]
    assert [s for s, _ in array.split(Part(6, 4))] == ["[2][1:0]", "[3][7:6]"]
    assert [s for s, _ in both.split(Part(28, 8))] == [".head[3:0]", ".rest[0][7:4]"]
    halves = NetType(8, fields=(("x", 4, NetType(4)), ("y", 0, NetType(4))))
    union = NetType(8, fields=(("a", 0, halves), ("b", 0, byte)))
    assert [s for s, _ in union.split(Part(2, 4))] == [".b[5:2]"]
