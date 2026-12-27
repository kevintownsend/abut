"""Routes that start or end at the top module's own ports."""

import pytest

from abut.cli import main
from abut.errors import AbutError
from abut.frontend import load_design
from abut.model import PORT
from conftest import route_to, routes

PACKAGE = """package p;
    typedef struct packed {logic valid; logic [6:0] data;} req_t;
endpackage
"""
INNER = """module inner (input logic [7:0] i, output logic [7:0] o);
    assign o = ~i;
endmodule
"""
MONITOR = """module monitor (input logic [7:0] i);
endmodule
"""
EDGE = "module edge1 ();\nendmodule\n"
EDGE2 = "module edge2 ();\nendmodule\n"
TOP = """module top import p::*; (
    input  req_t req_i,
    output req_t rsp_o
);
    edge1   u_e1 ();
    edge2   u_e2 ();
    inner   u_in (.i(req_i), .o(rsp_o));
    monitor u_m (.i(rsp_o));
endmodule
"""


@pytest.fixture
def design(write_sv):
    def write(top: str = TOP):
        return write_sv(a_package=PACKAGE, top=top, inner=INNER, monitor=MONITOR,
                        edge1=EDGE, edge2=EDGE2)
    return write


def ends(design, net: str) -> dict[str, set[str]]:
    """What drives and what reads a net, as `instance.port`."""
    n = design.nets[net]
    return {"from": {f"{c.instance}.{c.port}" for c in n.drivers},
            "to": {f"{c.instance}.{c.port}" for c in n.sinks}}


def error(sources, spec, tmp_path, match):
    with pytest.raises(AbutError, match=match):
        route_to(sources, spec, tmp_path / "out")


def test_input(design, tmp_path):
    spec = routes({"net": "req_i", "via": ["u_e1", "u_e2"]})
    plan, _, routed = route_to(design(), spec, tmp_path / "out")
    assert plan.routes[0].paths == {"u_in": [PORT, "u_e1", "u_e2", "u_in"]}
    assert ends(routed, "req_i") == {"from": {f"{PORT}.req_i"}, "to": {"u_e1.ft_req_i_in"}}
    assert ends(routed, "req_i__ft_u_e2") == {"from": {"u_e2.ft_req_i_out"}, "to": {"u_in.i"}}
    # The type comes from the port list.
    assert routed.nets["req_i__ft_u_e1"].declaration.type == "req_t"


def test_output_moves_the_driver(design, tmp_path):
    spec = routes({"net": "rsp_o", "via": ["u_e1", "u_e2"], "to": ["rsp_o"]})
    plan, _, routed = route_to(design(), spec, tmp_path / "out")
    assert plan.routes[0].paths == {PORT: ["u_in", "u_e1", "u_e2", PORT]}
    # The monitor has no route, so it stays with the driver.
    assert ends(routed, "rsp_o__ft_u_in") == {
        "from": {"u_in.o"}, "to": {"u_e1.ft_rsp_o_in", "u_m.i"}}
    assert ends(routed, "rsp_o__ft_u_e1") == {
        "from": {"u_e1.ft_rsp_o_out"}, "to": {"u_e2.ft_rsp_o_in"}}
    assert ends(routed, "rsp_o") == {"from": {"u_e2.ft_rsp_o_out"}, "to": {f"{PORT}.rsp_o"}}


def test_output_route_goes_everywhere_by_default(design, tmp_path):
    spec = routes({"net": "rsp_o", "via": ["u_e1"]})
    _, _, routed = route_to(design(), spec, tmp_path / "out")
    assert ends(routed, "rsp_o") == {
        "from": {"u_e1.ft_rsp_o_out"}, "to": {f"{PORT}.rsp_o", "u_m.i"}}


def test_output_route_to_a_block_leaves_the_driver(design, tmp_path):
    spec = routes({"net": "rsp_o", "via": ["u_e1"], "to": ["u_m"]})
    _, _, routed = route_to(design(), spec, tmp_path / "out")
    assert ends(routed, "rsp_o") == {
        "from": {"u_in.o"}, "to": {f"{PORT}.rsp_o", "u_e1.ft_rsp_o_in"}}


def test_output_with_different_paths(design, tmp_path):
    spec = routes({"net": "rsp_o", "via": ["u_e1", "u_e2"], "to": ["rsp_o"]},
                  {"net": "rsp_o", "via": ["u_e1"], "to": ["u_m"]})
    plan, _, routed = route_to(design(), spec, tmp_path / "out")
    assert len(plan.feedthroughs) == 2
    assert ends(routed, "rsp_o__ft_u_e1")["to"] == {"u_e2.ft_rsp_o_in", "u_m.i"}


@pytest.mark.parametrize("connections", [".i, .o", ".*"])
def test_implicit_connections(design, tmp_path, connections):
    top = f"""module top (input logic [7:0] i, output logic [7:0] o);
    edge1 u_e1 ();
    inner u_in ({connections});
endmodule
"""
    spec = routes({"net": "i", "via": ["u_e1"]}, {"net": "o", "via": ["u_e1"]})
    _, _, routed = route_to(design(top), spec, tmp_path / "out")
    assert ends(routed, "i__ft_u_e1")["to"] == {"u_in.i"}
    assert ends(routed, "o__ft_u_in")["from"] == {"u_in.o"}
    assert ends(routed, "o") == {"from": {"u_e1.ft_o_out"}, "to": {f"{PORT}.o"}}


PARTS = """module top (input logic [15:0] a, output logic [15:0] y);
    edge1 u_e1 ();
    edge2 u_e2 ();
    inner u_in (.i(a[7:0]), .o(y[7:0]));
    inner u_hi (.i(a[15:8]), .o(y[15:8]));
endmodule
"""


def test_parts_of_ports(design, tmp_path):
    spec = routes({"net": "a[7:0]", "via": ["u_e1"]},
                  {"net": "y[7:0]", "via": ["u_e1", "u_e2"]},
                  {"net": "y[15:8]", "via": ["u_e2"]})
    _, _, routed = route_to(design(PARTS), spec, tmp_path / "out")
    assert ends(routed, "a")["to"] == {"u_e1.ft_a_7_0_in", "u_hi.i"}
    assert ends(routed, "y") == {
        "from": {"u_e2.ft_y_7_0_out", "u_e2.ft_y_15_8_out"}, "to": {f"{PORT}.y"}}
    assert ends(routed, "y__ft_u_hi")["from"] == {"u_hi.o"}


def test_part_of_an_output_that_is_driven_whole(design, tmp_path):
    error(design(), routes({"net": "rsp_o.data", "via": ["u_e1"]}), tmp_path,
          r"u_in\.o also connects to other bits, as `rsp_o`")


def test_routes_that_share_bits_of_an_output(design, tmp_path):
    top = PARTS.replace("inner u_hi (", "monitor u_m (.i({4'd0, y[3:0]}));\n    inner u_hi (")
    error(design(top), routes({"net": "y[7:0]", "via": ["u_e1"], "to": ["y"]},
                              {"net": "y[3:0]", "via": ["u_e2"], "to": ["u_m"]}),
          tmp_path, r"`y\[3:0\]` has some of the same bits")


def test_output_that_logic_reads(design, tmp_path):
    top = TOP.replace("output req_t rsp_o", "output req_t rsp_o,\n    output logic any").replace(
        "endmodule", "    assign any = |rsp_o;\nendmodule")
    sources = design(top)
    error(sources, routes({"net": "rsp_o", "via": ["u_e1"]}), tmp_path,
          r"cannot be routed to the top module's port: it is also read at top\.sv:10")
    # A route to a block does not move the driver.
    route_to(sources, routes({"net": "rsp_o", "via": ["u_e1"], "to": ["u_m"]}), tmp_path / "ok")


def test_name_of_the_drivers_new_net_is_taken(design, tmp_path):
    top = TOP.replace("    edge1 ", "    logic rsp_o__ft_u_in;\n    edge1 ")
    error(design(top), routes({"net": "rsp_o", "via": ["u_e1"]}), tmp_path,
          "`rsp_o__ft_u_in` already exists")


def test_port_with_the_name_of_an_instance(design, tmp_path):
    top = TOP.replace("rsp_o", "u_m")
    error(design(top), routes({"net": "u_m", "via": ["u_e1"], "to": ["u_m"]}), tmp_path,
          "both an output port of the top module and an instance")


def test_input_is_not_a_destination(design, tmp_path):
    error(design(), routes({"net": "req_i", "via": ["u_e1"], "to": ["req_i"]}), tmp_path,
          "has no sink on req_i")


@pytest.mark.parametrize("ports, type_", [
    ("input req_t x, a, output logic [7:0] y", "req_t"),  # `a` has the type of `x`
    ("input logic [7:0] a, output logic [7:0] y", "logic [7:0]"),
    ("input wire [7:0] a, output logic [7:0] y", "logic [7:0]"),
    ("input signed [7:0] a, output logic [7:0] y", "logic signed [7:0]"),
])
def test_types_in_the_port_list(design, tmp_path, ports, type_):
    top = f"""module top import p::*; ({ports});
    edge1 u_e1 ();
    inner u_in (.i(a), .o(y));
endmodule
"""
    _, _, routed = route_to(design(top), routes({"net": "a", "via": ["u_e1"]}), tmp_path / "out")
    assert routed.nets["a__ft_u_e1"].declaration.type == type_


def test_ports_declared_in_the_body(design, tmp_path):
    top = """module top (a, y);
    input  [7:0] a;
    output [7:0] y;
    edge1 u_e1 ();
    inner u_in (.i(a), .o(y));
endmodule
"""
    spec = routes({"net": "a", "via": ["u_e1"]}, {"net": "y", "via": ["u_e1"]})
    _, _, routed = route_to(design(top), spec, tmp_path / "out")
    assert ends(routed, "y") == {"from": {"u_e1.ft_y_out"}, "to": {f"{PORT}.y"}}


CLOCKED = "module edge1 (input logic ck);\nendmodule\n"
ALIGNED = """module top (input logic clk, input logic [7:0] a,
            output logic [7:0] y, output logic [7:0] z, output logic [15:0] w);
    edge1 u_e1 (.ck(clk));
    edge2 u_e2 ();
    inner u_y (.i(a), .o(y));
    inner u_z (.i(a), .o(z));
    inner u_l (.i(a), .o(w[7:0]));
    inner u_h (.i(a), .o(w[15:8]));
endmodule
"""


@pytest.fixture
def clocked(write_sv):
    return write_sv(top=ALIGNED, inner=INNER, edge1=CLOCKED, edge2=EDGE2)


CLOCK = ({"name": "edge1", "clock": "ck"},)


def test_aligned_outputs(clocked, tmp_path):
    y = {"net": "y", "via": ["u_e1"], "registers": 2}
    z = {"net": "z", "via": ["u_e1"], "registers": 2}
    plan, _, _ = route_to(clocked, routes(y, z, modules=CLOCK, aligned=(["y", "z"],)),
                          tmp_path / "ok")
    assert [r.latency for r in plan.routes] == [{PORT: 2}, {PORT: 2}]
    error(clocked, routes(y, modules=CLOCK, aligned=(["y", "z"],)), tmp_path,
          "nets reach the top module's output with different .*`y` after 2, `z` after 0")


def test_parts_of_an_output_in_different_cycles(clocked, tmp_path):
    spec = routes({"net": "w[15:8]", "via": ["u_e1"], "registers": 1}, modules=CLOCK)
    plan, _, _ = route_to(clocked, spec, tmp_path / "out")
    (warning,) = plan.warnings
    assert warning.startswith("the top module's output reads parts of `w` in different cycles")
    assert "w[15:8] after 1" in warning and "w[7:0] after 0" in warning


def nets(capsys, *args) -> list[list[str]]:
    assert main(["nets", *map(str, args)]) == 0
    return [line.split() for line in capsys.readouterr().out.splitlines()]


def test_ports_are_listed(design, tmp_path, capsys):
    sources = design()
    assert nets(capsys, "--top", "top", *sources)[1:] == [
        ["rsp_o", "8", "u_in", "u_m"],
        ["1", "net(s)", "between", "blocks,", "1", "connection(s)"],
        ["2", "connection(s)", "to", "the", "top", "module's", "ports", "not", "listed;",
         "--ports", "lists", "them"],
    ]
    spec = tmp_path / "routes.toml"
    spec.write_text('top = "top"\n[[route]]\nnet = "rsp_o"\nvia = ["u_e1"]\nto = ["rsp_o"]\n')
    assert nets(capsys, "--ports", "-r", spec, *sources) == [
        ["net", "bits", "from", "to", "via"],
        ["req_i", "8", PORT, "u_in", "-"],
        ["rsp_o", "8", "u_in", "u_m", "-"],
        ["rsp_o", "8", "u_in", PORT, "u_e1"],
        ["2", "net(s)", "between", "blocks", "or", "ports,", "3", "connection(s)"],
    ]


def test_parts_of_ports_are_listed(design, capsys):
    lines = nets(capsys, "--ports", "--top", "top", *design(PARTS))
    assert ["y[7:0]", "8", "u_in", PORT] in lines and ["a[15:8]", "8", PORT, "u_hi"] in lines
    assert not [line for line in lines if line[0] == "note:"]


def test_input_that_logic_reads_is_noted_with_ports(design, capsys):
    top = """module top (input logic [7:0] a, output logic [7:0] y);
    logic [7:0] b;
    assign b = ~a;
    inner u_in (.i(b), .o(y));
endmodule
"""
    sources = design(top)
    assert "note:" not in str(nets(capsys, "--top", "top", *sources))
    assert ["note:", "a", "from", PORT] in [
        line[:4] for line in nets(capsys, "--ports", "--top", "top", *sources)]


def test_ports_are_connections_of_their_net(design):
    found = load_design(design(), "top")
    assert found.nets["req_i"].is_top_port and found.nets["rsp_o"].is_top_port
    assert set(found.instances) == {"u_e1", "u_e2", "u_in", "u_m"}
