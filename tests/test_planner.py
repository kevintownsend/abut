"""Planner cases beyond the 2x2 example, and the errors for unsupported cases."""

import pytest

from abut.errors import AbutError
from abut.frontend import load_design
from abut.planner import plan_feedthroughs
from abut.routes import parse_routes

from conftest import EMPTY, SINK, SOURCE, route_to, routes, trace_to_source

EMPTY2 = EMPTY.replace("module empty", "module empty2")

# One net, two sinks, and two different blocks it could pass through.
TWO_SINKS = """
module top ();
    logic [3:0] n;
    source #(4) u_s  (.o(n));
    empty       u_f1 ();
    empty2      u_f2 ();
    sink   #(4) u_t1 (.i(n));
    sink   #(4) u_t2 (.i(n));
endmodule
"""


@pytest.fixture
def two_sinks(write_sv):
    return write_sv(top=TWO_SINKS, source=SOURCE, sink=SINK, empty=EMPTY, empty2=EMPTY2)


def plan_error(sources, *entries, match):
    with pytest.raises(AbutError, match=match):
        plan_feedthroughs(load_design(sources, "top"), parse_routes(routes(*entries)))


def test_shared_feedthrough_for_two_sinks(two_sinks, tmp_path):
    plan, _, out = route_to(two_sinks, routes({"net": "n", "via": ["u_f1"]}), tmp_path / "out")
    assert [(ft.instance, ft.width) for ft in plan.feedthroughs] == [("u_f1", 4)]
    assert out.nets["n"].sinks[0].instance == "u_f1" and len(out.nets["n"].sinks) == 1
    for sink in ("u_t1", "u_t2"):
        assert trace_to_source(out, sink, "i") == ("u_s", "o")


def test_chain_of_feedthroughs(two_sinks, tmp_path):
    spec = routes({"net": "n", "via": ["u_f1", "u_f2"]})
    plan, _, out = route_to(two_sinks, spec, tmp_path / "out")
    assert [(ft.instance, ft.in_net) for ft in plan.feedthroughs] == [
        ("u_f1", "n"), ("u_f2", "n__ft_u_f1")]
    assert trace_to_source(out, "u_t1", "i") == ("u_s", "o")


def test_routes_branch_after_a_shared_block(two_sinks, tmp_path):
    #   u_s -> u_f1 -> u_t1
    #               -> u_f2 -> u_t2
    spec = routes({"net": "n", "to": ["u_t1"], "via": ["u_f1"]},
                  {"net": "n", "to": ["u_t2"], "via": ["u_f1", "u_f2"]})
    plan, _, out = route_to(two_sinks, spec, tmp_path / "out")
    assert [ft.instance for ft in plan.feedthroughs] == ["u_f1", "u_f2"]
    assert {(r.connection.instance, r.new_net) for r in plan.reconnects} == {
        ("u_t1", "n__ft_u_f1"), ("u_t2", "n__ft_u_f2")}
    for sink in ("u_t1", "u_t2"):
        assert trace_to_source(out, sink, "i") == ("u_s", "o")


def test_sinks_without_a_route_stay_on_the_original_net(two_sinks, tmp_path):
    spec = routes({"net": "n", "to": ["u_t2"], "via": ["u_f1"]})
    _, _, out = route_to(two_sinks, spec, tmp_path / "out")
    assert {c.instance for c in out.nets["n"].sinks} == {"u_f1", "u_t1"}
    assert trace_to_source(out, "u_t2", "i") == ("u_s", "o")


def test_nothing_changes_without_routes(two_sinks, tmp_path):
    _, written, _ = route_to(two_sinks, routes(), tmp_path / "out")
    assert [p.read_text() for p in written] == [p.read_text() for p in two_sinks]


@pytest.mark.parametrize(("entries", "message"), [
    ([{"net": "x", "via": ["u_f1"]}], "`x` is not in the top module"),
    ([{"net": "n", "via": ["u_x"]}], "u_x is not in the design"),
    ([{"net": "n", "via": ["u_s"]}], "is the net's driver"),
    ([{"net": "n", "via": ["u_f1"], "to": ["u_f2"]}], "no sink on u_f2"),
    ([{"net": "n", "via": ["u_t1"]}], "also reads it"),
    ([{"net": "n", "via": ["u_f1"]}, {"net": "n", "via": ["u_f2"], "to": ["u_t1"]}],
     "more than one route goes to u_t1"),
    ([{"net": "n", "via": ["u_f1", "u_f2"], "to": ["u_t1"]},
      {"net": "n", "via": ["u_f2"], "to": ["u_t2"]}], "must form a tree"),
    ([{"net": "n", "via": ["u_f1", "u_f2"], "to": ["u_t1"]},
      {"net": "n", "via": ["u_f2", "u_f1"], "to": ["u_t2"]}], "must form a tree"),
])
def test_impossible_routes(two_sinks, entries, message):
    plan_error(two_sinks, *entries, match=message)


def test_net_on_a_top_level_port(write_sv):
    top = """
    module top (output logic n);
        source u_s (.o(n));
        empty  u_f ();
        sink   u_t (.i(n));
    endmodule
    """
    sources = write_sv(top=top, source=SOURCE, sink=SINK, empty=EMPTY)
    plan_error(sources, {"net": "n", "via": ["u_f"]}, match="top-level port")


def test_repeated_module_needs_a_choice(write_sv):
    top = """
    module top ();
        logic n;
        source u_s (.o(n));
        empty  u_f ();
        empty  u_g ();
        sink   u_t (.i(n));
    endmodule
    """
    sources = write_sv(top=top, source=SOURCE, sink=SINK, empty=EMPTY)
    plan_error(sources, {"net": "n", "via": ["u_f"]}, match=r"Add a \[\[module\]\] entry")


def test_routes_for_another_top(two_sinks):
    with pytest.raises(AbutError, match="top `other`"):
        plan_feedthroughs(load_design(two_sinks, "top"), parse_routes({"top": "other"}))


def test_design_errors_are_reported(write_sv):
    sources = write_sv(top="module top (); undeclared u_x (); endmodule")
    with pytest.raises(AbutError, match="errors"):
        load_design(sources, "top")


# Reads and drivers that are not ports of the top module's direct children.
OTHER_READS = [
    "assign x = n;",
    "wire y = n;",
    "always_comb x = n;",
    "if (1) begin : g\n sink u_g (.i(n)); end",
    "for (genvar i = 0; i < 2; i++) begin : g\n sink u_g (.i(n)); end",
    "peek u_p ();",
    "always_comb v[n] = 1'b1;",
]
PEEK = "module peek ();\n    wire q = top.n;\nendmodule\n"


def top_with(extra: str) -> str:
    return f"""module top ();
    logic n, x;
    logic [1:0] v;
    source u_s (.o(n));
    empty  u_f ();
    sink   u_t (.i(n));
    {extra}
endmodule
"""


@pytest.mark.parametrize("extra", OTHER_READS)
def test_reads_abut_cannot_reroute(write_sv, extra):
    sources = write_sv(top=top_with(extra), source=SOURCE, sink=SINK, empty=EMPTY, peek=PEEK)
    place = ("peek.sv:2" if "peek" in extra else "top.sv:8" if "\n" in extra else "top.sv:7")
    plan_error(sources, {"net": "n", "via": ["u_f"]}, match=f"is read at {place}, which")

    # Naming the sinks accepts that the other reads stay on the original net.
    plan = plan_feedthroughs(
        load_design(sources, "top"),
        parse_routes(routes({"net": "n", "via": ["u_f"], "to": ["u_t"]})),
    )
    assert plan.routes[0].not_rerouted == [place]
    assert [r.connection.instance for r in plan.reconnects] == ["u_t"]


def test_only_unreachable_sinks(write_sv):
    top = top_with("assign x = n;").replace("sink   u_t (.i(n));", "")
    sources = write_sv(top=top, source=SOURCE, empty=EMPTY)
    plan_error(sources, {"net": "n", "via": ["u_f"]}, match="no sinks to route to: it is read at")


@pytest.mark.parametrize("extra", [
    "assign n = x;",
    "assign {x, n} = 2'b0;",
    "if (1) begin : g source u_g (.o(n)); end",
])
def test_drivers_outside_direct_children(write_sv, extra):
    top = top_with(extra).replace("logic n, x;", "wire n, x;")
    sources = write_sv(top=top, source=SOURCE, sink=SINK, empty=EMPTY)
    plan_error(sources, {"net": "n", "via": ["u_f"], "to": ["u_t"]}, match="is driven at top.sv:7")


def test_unrelated_uses_are_ignored(write_sv):
    """Other nets, shadowing names and generate branches not taken do not count."""
    extra = """
    assign x = v[0];
    if (0) begin : g sink u_g (.i(n)); end
    if (1) begin : h logic n; assign n = 1'b0; wire y = n; end
    """
    sources = write_sv(top=top_with(extra), source=SOURCE, sink=SINK, empty=EMPTY)
    plan = plan_feedthroughs(
        load_design(sources, "top"), parse_routes(routes({"net": "n", "via": ["u_f"]})))
    assert plan.routes[0].not_rerouted == []


IMPLICIT = """module top ();
    logic n, k;
    source u_s (.o(n));
    source u_k (.o(k));
    empty  u_f ();
    named  u_t ({});
endmodule
"""
NAMED = "module named (input logic n, input logic k);\nendmodule\n"


@pytest.mark.parametrize("before, after", [
    (".n, .k", ".n(n__ft_u_f), .k"),
    (".k, .n", ".k, .n(n__ft_u_f)"),
    (".*", ".*, .n(n__ft_u_f)"),
    (".k(k), .*", ".k(k), .*, .n(n__ft_u_f)"),
    (".*, .n", ".*, .n(n__ft_u_f)"),
    (".*, .n(n)", ".*, .n(n__ft_u_f)"),
    (".n(n), .*", ".n(n__ft_u_f), .*"),
])
def test_implicit_connections(write_sv, tmp_path, before, after):
    sources = write_sv(top=IMPLICIT.format(before), source=SOURCE, named=NAMED, empty=EMPTY)
    # route_to elaborates the result, so invalid output fails here.
    _, written, out = route_to(sources, routes({"net": "n", "via": ["u_f"]}), tmp_path / "out")
    assert f"u_t ({after});" in written[0].read_text()
    assert trace_to_source(out, "u_t", "n") == ("u_s", "o")
    assert trace_to_source(out, "u_t", "k") == ("u_k", "o")


def test_two_nets_rerouted_on_a_wildcard(write_sv, tmp_path):
    sources = write_sv(top=IMPLICIT.format(".*"), source=SOURCE, named=NAMED, empty=EMPTY)
    spec = routes({"net": "n", "via": ["u_f"]}, {"net": "k", "via": ["u_f"]})
    _, _, out = route_to(sources, spec, tmp_path / "out")
    assert trace_to_source(out, "u_t", "n") == ("u_s", "o")
    assert trace_to_source(out, "u_t", "k") == ("u_k", "o")


def test_feedthrough_in_a_block_with_a_wildcard(write_sv, tmp_path):
    """The block carries n through, and its own k arrives through another block."""
    top = """module top ();
    logic n, k;
    source u_s (.o(n));
    source u_k (.o(k));
    empty  u_f ();
    other  u_g (.*);
    sink   u_t (.i(n));
endmodule
"""
    other = "module other (input logic k);\nendmodule\n"
    sources = write_sv(top=top, source=SOURCE, sink=SINK, empty=EMPTY, other=other)
    spec = routes({"net": "n", "via": ["u_g"]}, {"net": "k", "via": ["u_f"]})
    _, _, out = route_to(sources, spec, tmp_path / "out")
    assert trace_to_source(out, "u_t", "i") == ("u_s", "o")
    assert trace_to_source(out, "u_g", "k") == ("u_k", "o")
