"""Routes into wrappers: modules that are themselves made of blocks."""

import re

import pytest

from abut.cli import main
from abut.errors import AbutError
from abut.frontend import load_design
from abut.hierarchy import flatten
from conftest import EMPTY, REPO, SINK, SOURCE, route_to, routes

LEAVES = """
module src (input logic clk, output logic [7:0] o, output logic [7:0] c);
    assign o = 8'd1;
    assign c = 8'd2;
endmodule
module snk (input logic clk, input logic [7:0] i);
endmodule
module left (input logic clk, output logic [7:0] q);
    assign q = 8'd3;
endmodule
module right (input logic clk, input logic [7:0] cfg, input logic [7:0] q, output logic [7:0] y);
    assign y = cfg ^ q;
endmodule
"""
CLUSTER = """
module cluster (input logic clk, input logic [7:0] cfg_i, output logic [7:0] y);
    logic [7:0] q;
    left  u_l (.clk(clk), .q(q));
    right u_r (.clk(clk), .cfg(cfg_i), .q(q), .y(y));
endmodule
"""
TOP = """
module top (input logic clk, output logic [7:0] y);
    logic [7:0] data;
    logic [7:0] cfg;
    src     u_a  (.clk(clk), .o(data), .c(cfg));
    cluster u_cl (.clk(clk), .cfg_i(cfg), .y(y));
    snk     u_d  (.clk(clk), .i(data));
endmodule
"""
CROSS = {"net": "data", "via": ["u_cl.u_l", "u_cl.u_r"]}
CLOCKS = tuple({"name": m, "clock": "clk"} for m in ("left", "right", "snk"))


@pytest.fixture
def design(write_sv):
    def write(top: str = TOP, cluster: str = CLUSTER, leaves: str = LEAVES):
        return write_sv(top=top, cluster=cluster, leaves=leaves)
    return write


def error(sources, spec, tmp_path, match):
    with pytest.raises(AbutError, match=match):
        route_to(sources, spec, tmp_path / "out")


def text_of(written, name: str) -> str:
    return next(p for p in written if p.name == f"{name}.sv").read_text()


def readers(design, net: str) -> set[str]:
    return {f"{c.instance}.{c.port}" for c in flatten(design).nets[net].sinks}


def test_example_of_the_decision_record(write_sv, tmp_path):
    """The record shows the RTL that this must give."""
    record = (REPO / "docs/decisions/0010-nested-blocks.md").read_text()
    before, after = re.findall(r"```systemverilog\n(.*?)```", record, re.S)
    leaves = """
module left (input logic clk, output logic [7:0] q);
endmodule
module right (input logic [7:0] cfg, input logic [7:0] q, output logic [7:0] y);
endmodule
"""
    sources = write_sv(top=TOP, cluster=before, leaves=LEAVES[:LEAVES.index("module left")]
                       + leaves)
    spec = routes(CROSS, {"net": "cfg", "via": ["u_cl.u_l"], "to": ["u_cl.u_r"]})
    _, written, _ = route_to(sources, spec, tmp_path / "out")

    def lines(text):  # without comments, and each statement on one line
        text = re.sub(r"//.*", "", text)
        return sorted(" ".join(s.split()).replace("( ", "(") for s in text.split(";"))
    assert lines(text_of(written, "cluster")) == lines(after)


def test_report(design, tmp_path, capsys):
    spec = tmp_path / "routes.toml"
    spec.write_text('top = "top"\n[[route]]\nnet = "data"\nvia = ["u_cl.u_l", "u_cl.u_r"]\n')
    sources = [str(p) for p in design()]
    assert main(["plan", "-r", str(spec), *sources]) == 0
    out = capsys.readouterr().out
    assert "data: u_a -> u_cl.u_l -> u_cl.u_r -> u_d\n" in out
    assert "through u_cl (cluster): ft_data_in -> ft_data_out, 8 bit(s), by way of " in out
    assert "2 feedthrough(s)" in out


def test_wrapper_as_a_whole(design, tmp_path):
    _, written, _ = route_to(design(), routes({"net": "data", "via": ["u_cl"]}), tmp_path / "out")
    assert "assign ft_data_out = ft_data_in;" in text_of(written, "cluster")


def test_out_of_a_wrapper(design, tmp_path):
    """The driver inside moves, and the wrapper keeps its port."""
    spec = routes({"net": "y", "via": ["u_cl.u_l", "u_d"]})
    plan, _, routed = route_to(design(), spec, tmp_path / "out")
    assert plan.routes[0].paths == {"(port)": ["u_cl.u_r", "u_cl.u_l", "u_d", "(port)"]}
    inner = routed.wrappers["u_cl"]
    assert readers(routed, "u_cl.y__ft_u_r") == {"u_cl.u_l.ft_y_in"}
    assert [d.instance for d in inner.nets["y"].drivers] == ["u_cl.u_l"]


def test_net_inside_a_wrapper(design, tmp_path):
    cluster = CLUSTER.replace("endmodule", "    snk u_m (.clk(clk), .i(cfg_i));\nendmodule")
    spec = routes({"net": "u_cl.q", "via": ["u_cl.u_m"]},
                  modules=({"name": "snk", "layout": "unique"},))
    plan, written, _ = route_to(design(cluster=cluster), spec, tmp_path / "out")
    assert plan.routes[0].net == "u_cl.q"
    assert "module snk__u_cl__u_m" in text_of(written, "leaves")
    assert ".ft_q_in(q)" in text_of(written, "cluster")


def test_layout_shared_by_blocks_at_different_levels(design, tmp_path):
    cluster = CLUSTER.replace("endmodule", "    snk u_m (.clk(clk), .i(cfg_i));\nendmodule")
    group = {"name": "snk", "instances": ["u_d", "u_cl.u_m"]}
    spec = routes({"net": "u_cl.q", "via": ["u_cl.u_m"]},
                  modules=({"name": "snk", "groups": [group]},))
    _, written, _ = route_to(design(cluster=cluster), spec, tmp_path / "out")
    assert ".ft_q_in('0), .ft_q_out()" in text_of(written, "top")


def test_readers_without_a_route_stay_at_the_entry(design, tmp_path):
    cluster = CLUSTER.replace(
        "endmodule", "    snk2 u_m (.i(cfg_i));\n    logic p;\n    assign p = ^cfg_i;\nendmodule")
    leaves = LEAVES + "module snk2 (input logic [7:0] i);\nendmodule\n"
    spec = routes({"net": "cfg", "via": ["u_d", "u_cl.u_l"], "to": ["u_cl.u_r"], "registers": 1},
                  modules=CLOCKS)
    plan, _, routed = route_to(design(cluster=cluster, leaves=leaves), spec, tmp_path / "out")
    (route,) = plan.routes
    assert route.paths["u_cl.u_m"] == ["u_a", "u_d", "u_cl.u_m"]
    assert route.latency == {"u_cl.u_r": 2, "u_cl.u_m": 1}
    assert route.not_rerouted == ["cluster.sv:8"]
    assert readers(routed, "cfg__ft_u_d") == {"u_cl.u_m.i", "u_cl.u_l.ft_cfg_in"}
    spec["route"][0].pop("to")
    error(design(cluster=cluster, leaves=leaves), spec, tmp_path, "list them, e.g. `to = ")


def test_wrapper_that_passes_on_what_it_reads(design, tmp_path):
    """The wrapper gets a new output, but no new input."""
    top = TOP.replace(".i(data)", ".i(cfg)")
    spec = routes({"net": "cfg", "via": ["u_cl.u_r", "u_cl.u_l"]})
    plan, written, routed = route_to(design(top), spec, tmp_path / "out")
    assert plan.routes[0].paths == {
        "u_cl.u_r": ["u_a", "u_cl.u_r"], "u_d": ["u_a", "u_cl.u_r", "u_cl.u_l", "u_d"]}
    ports = routed.modules["cluster"].port_names
    assert "ft_cfg_out" in ports and "ft_cfg_in" not in ports
    assert "assign ft_cfg_out = cfg;" in text_of(written, "leaves")


PARTS_TOP = """
module top (input logic clk);
    typedef struct packed { logic [7:0] hi; logic [7:0] lo; } pair_t;
    pair_t p;
    logic [7:0] n;
    src   u_a (.clk(clk), .o(p.hi), .c(p.lo));
    left  u_x (.clk(clk), .q(n));
    wrap  u_w (.clk(clk), .both({n, p.hi}), .low(p.lo));
endmodule
"""
WRAP = """
module wrap (input logic clk, input logic [15:0] both, input logic [7:0] low);
    logic [7:0] unused;
    snk   u_m (.clk(clk), .i(low));
    snk2  u_n (.i(both[7:0]), .j(both[15:8]));
endmodule
"""
SNK2 = "module snk2 (input logic [7:0] i, input logic [7:0] j);\nendmodule\n"


def test_through_a_whole_wrapper_and_to_a_block_in_it(write_sv, tmp_path):
    top = """module top ();
    logic n;
    source u_s (.o(n));
    empty  u_f ();
    wrap   u_w (.i(n));
    sink   u_t (.i(n));
endmodule
"""
    wrap = "module wrap (input logic i);\n    sink u_a (.i(i));\nendmodule\n"
    sources = write_sv(top=top, wrap=wrap, source=SOURCE, sink=SINK, empty=EMPTY)
    plan, _, _ = route_to(sources, routes(
        {"net": "n", "via": ["u_f"], "to": ["u_w.u_a"]},
        {"net": "n", "via": ["u_f", "u_w"], "to": ["u_t"]}), tmp_path / "out")
    (route,) = plan.routes
    assert route.paths == {"u_w.u_a": ["u_s", "u_f", "u_w.u_a"],
                           "u_t": ["u_s", "u_f", "u_w", "u_t"]}


def test_parts_and_concatenations_at_a_wrapper(write_sv, tmp_path):
    sources = write_sv(top=PARTS_TOP, wrap=WRAP, leaves=LEAVES + SNK2)
    spec = routes({"net": "n", "via": ["u_w.u_m"]}, {"net": "p.hi", "via": ["u_w.u_m"]},
                  {"net": "p.lo", "via": ["u_x", "u_w.u_n"]})
    _, written, routed = route_to(sources, spec, tmp_path / "out")
    text = text_of(written, "wrap")
    assert ".ft_n_in(both[15:8])" in text and ".ft_p_hi_in(both[7:0])" in text
    assert ".i(both__ft_u_m[7:0]), .j(both__ft_u_m[15:8])" in text
    assert text.count("logic [15:0] both__ft_u_m;") == 1
    assert "pair_t p__ft_u_x;" in text_of(written, "top")
    assert readers(routed, "u_w.low__ft_u_n") == {"u_w.u_m.i"}


@pytest.mark.parametrize("connections", [".clk, .cfg(cfg_i), .q, .y", ".*, .cfg(cfg_i)"])
def test_implicit_connections_in_a_wrapper(design, tmp_path, connections):
    cluster = CLUSTER.replace(".clk(clk), .cfg(cfg_i), .q(q), .y(y)", connections).replace(
        "endmodule", "    snk2 u_m (.i(cfg_i));\nendmodule")
    leaves = LEAVES + "module snk2 (input logic [7:0] i);\nendmodule\n"
    spec = routes({"net": "u_cl.q", "via": ["u_cl.u_m"]}, {"net": "y", "via": ["u_cl.u_l", "u_d"]})
    _, _, routed = route_to(design(cluster=cluster, leaves=leaves), spec, tmp_path / "out")
    assert readers(routed, "u_cl.q__ft_u_m") == {"u_cl.u_r.q"}


def test_clocks_are_followed_out_of_wrappers(design, tmp_path):
    cluster = CLUSTER.replace("clk", "ck").replace(".ck(", ".clk(")
    top = TOP.replace("u_cl (.clk(clk)", "u_cl (.ck(clk)")
    spec = routes({"net": "cfg", "via": ["u_d", "u_cl.u_l"], "registers": 1}, modules=CLOCKS)
    plan, _, _ = route_to(design(top, cluster), spec, tmp_path / "out")
    assert plan.routes[0].latency == {"u_cl.u_r": 2}
    other = top.replace("(input logic clk,", "(input logic clk, input logic clk2,").replace(
        ".ck(clk)", ".ck(clk2)")
    error(design(other, cluster), spec, tmp_path,
          "different clocks: `clk` in u_d and `clk2` in u_cl.u_l|"
          "different clocks: `clk2` in u_cl.u_l and `clk` in u_d")


def test_aligned_nets_at_different_levels(design, tmp_path):
    late = {"net": "cfg", "via": ["u_d"], "registers": 1}
    error(design(), routes(late, modules=CLOCKS, aligned=(["cfg", "u_cl.q"],)), tmp_path,
          "reach u_cl.u_r with different numbers of added cycles: `cfg` after 1, `u_cl.q` after 0")
    cluster = CLUSTER.replace("endmodule", "    snk2 u_m (.clk(clk));\nendmodule")
    leaves = LEAVES + "module snk2 (input logic clk);\nendmodule\n"
    same = {"net": "u_cl.q", "via": ["u_cl.u_m"], "registers": 1}
    spec = routes(late, same, modules=(*CLOCKS, {"name": "snk2", "clock": "clk"}),
                  aligned=(["cfg", "u_cl.q"],))
    route_to(design(cluster=cluster, leaves=leaves), spec, tmp_path / "out")


REPEATED = TOP.replace("endmodule", "    cluster u_c2 (.clk(clk), .cfg_i(data), .y());\nendmodule")


@pytest.mark.parametrize("entry", [
    CROSS | {"to": ["u_d"]}, {"net": "u_c2.q", "via": ["u_c2.u_m"]},
])
def test_wrapper_used_twice(design, tmp_path, entry):
    cluster = CLUSTER.replace("endmodule", "    snk u_m (.clk(clk), .i(cfg_i));\nendmodule")
    error(design(REPEATED, cluster), routes(entry), tmp_path,
          "module `cluster` has 2 instances. Routes into a module that is used more than once")


def test_block_in_a_wrapper_used_twice_cannot_change(design, tmp_path):
    top = REPEATED.replace("snk     u_d", "left    u_e  (.clk(clk), .q());\n    snk     u_d")
    group = {"name": "left", "instances": ["u_e", "u_cl.u_l", "u_c2.u_l"]}
    spec = routes({"net": "data", "via": ["u_e"], "to": ["u_d"]},
                  modules=({"name": "left", "groups": [group]},))
    error(design(top), spec, tmp_path, "needs a changed connection, but it is inside u_c")


def test_copy_of_a_wrapper(design, tmp_path):
    error(design(), routes(CROSS, modules=({"name": "cluster", "layout": "unique"},)), tmp_path,
          "routes go into u_cl, and abut cannot change what is inside a copy yet")


@pytest.mark.parametrize("entry, message", [
    ({"net": "u_cl.cfg_i", "via": ["u_cl.u_l"]}, "it has outside, `cfg`"),
    ({"net": "u_cl.nope", "via": ["u_cl.u_l"]}, "u_cl has no net or part `nope`"),
    ({"net": "u_no.q", "via": ["u_cl.u_l"]}, "`u_no` is not in the top module"),
    ({"net": "u_cl.q", "via": ["u_d"]}, "is inside u_cl, and u_d is not"),
    ({"net": "data", "via": ["u_cl.u_no"]}, "via instance u_cl.u_no is not in the design"),
    ({"net": "data", "via": ["u_no.u_l"]}, "via instance u_no.u_l is not in the design"),
    ({"net": "data", "via": ["u_cl.u_l"], "to": ["u_cl.u_r"]}, "has no sink on u_cl"),
    ({"net": "cfg", "via": ["u_cl.u_l"], "to": ["u_cl"]}, "must list the blocks there, not u_cl"),
    ({"net": "cfg", "via": ["u_cl.u_l"], "to": ["u_cl.u_no"]}, "no sink on u_cl.u_no"),
    ({"net": "cfg", "via": ["u_cl.u_l", "u_d"], "to": ["u_cl.u_r"]}, "come back into it"),
    ({"net": "data", "via": ["u_cl.u_l", "u_cl"]}, "as a whole and through blocks inside"),
])
def test_impossible_routes(design, tmp_path, entry, message):
    error(design(), routes(entry), tmp_path, message)


def test_shared_exit_needs_every_reader(design, tmp_path):
    """Whatever reads the net outside gets it from the wrapper's one output."""
    top = TOP.replace("endmodule", "    snk2 u_e (.i(y));\nendmodule")
    leaves = LEAVES + "module snk2 (input logic [7:0] i);\nendmodule\n"
    spec = routes({"net": "y", "via": ["u_cl.u_l"], "to": ["u_e"]})
    error(design(top, leaves=leaves), spec, tmp_path,
          "leave u_cl after u_cl.u_l, also on the way to the top module's output")


def test_wrapper_port_that_logic_drives(design, tmp_path):
    cluster = CLUSTER.replace(".y(y)", ".y(r)").replace(
        "logic [7:0] q;", "logic [7:0] q, r;\n    assign y = ~r;")
    error(design(cluster=cluster), routes({"net": "y", "via": ["u_cl.u_l"]}), tmp_path,
          "cannot be routed inside u_cl: there it is `y`, which is driven at cluster.sv")


def nets(capsys, *args) -> list[str]:
    assert main(["nets", *map(str, args)]) == 0
    return capsys.readouterr().out.splitlines()


def test_nets_open(design, capsys):
    sources = design()
    assert [x.split() for x in nets(capsys, "--top", "top", "--open", "cluster", *sources)[1:4]] \
        == [["data", "8", "u_a", "u_d"], ["cfg", "8", "u_a", "u_cl.u_r"],
            ["u_cl.q", "8", "u_cl.u_l", "u_cl.u_r"]]
    assert main(["nets", "--top", "top", "--open", "snake", *map(str, sources)]) == 2
    assert main(["nets", "--top", "top", "--open", "snk", *map(str, sources)]) == 2
    err = capsys.readouterr().err
    assert "module `snake` cannot be opened" in err and "has no blocks inside it" in err


def test_nets_open_of_a_module_used_twice(design, capsys):
    out = nets(capsys, "--top", "top", "--open", "cluster", *design(REPEATED))
    assert "u_c2.q     8  u_c2.u_l  u_c2.u_r" in out
    assert "data       8  u_a       u_c2.u_r" in out


def test_nets_with_routes_opens_their_wrappers(design, tmp_path, capsys):
    spec = tmp_path / "routes.toml"
    spec.write_text('top = "top"\n[[route]]\nnet = "data"\nvia = ["u_cl.u_l", "u_cl.u_r"]\n')
    out = nets(capsys, "-r", spec, *design())
    assert [x.split(maxsplit=4) for x in out[1:4]] == [
        ["data", "8", "u_a", "u_d", "u_cl.u_l, u_cl.u_r"],
        ["cfg", "8", "u_a", "u_cl.u_r", "-"], ["u_cl.q", "8", "u_cl.u_l", "u_cl.u_r", "-"]]


def test_nets_open_keeps_what_cannot_be_followed(design, capsys):
    """Logic in the wrapper drives its output, and a repeated net drives its input."""
    cluster = CLUSTER.replace(".y(y)", ".y(r)").replace(
        "logic [7:0] q;", "logic [7:0] q, r;\n    assign y = ~r;")
    top = TOP.replace(".cfg_i(cfg)", ".cfg_i({2{cfg[3:0]}})").replace(
        "endmodule", "    snk2 u_e (.i(y));\nendmodule")
    leaves = LEAVES + "module snk2 (input logic [7:0] i);\nendmodule\n"
    out = nets(capsys, "--top", "top", "--open", "cluster", *design(top, cluster, leaves))
    rows = [x.split() for x in out[1:]]
    assert ["y", "8", "u_cl", "u_e"] in rows
    assert ["cfg[3:0]", "4", "u_a", "u_cl"] in rows
    assert ["u_cl.cfg_i", "8", "u_cl", "u_cl.u_r"] in rows


def test_wrapper_on_one_line(design, tmp_path):
    cluster = " ".join(CLUSTER.split())
    route_to(design(cluster=cluster), routes(CROSS), tmp_path / "out")


def test_flat_design_is_the_same_without_wrappers(design):
    found = load_design(design(), "top")
    flat = flatten(found)
    assert list(flat.nets) == list(found.nets) and list(flat.instances) == list(found.instances)
