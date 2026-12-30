"""Designs in which some modules have no source, such as memories, pads and PLLs."""

import pytest

from abut.cli import main
from abut.connections import block_connections, notes
from abut.errors import AbutError
from abut.frontend import load_design
from abut.planner import plan_feedthroughs
from abut.rewrite import rewrite
from abut.routes import parse_routes
from conftest import EMPTY, SINK, SOURCE, routes

# A block with a memory in it.
BLOCK = """
module block (input logic clk, input logic i, output logic o);
    if (1) begin : g
        sram #(.DEPTH(32)) u_mem (.clk, .d(i), .q(o), .*);
    end
endmodule
"""


def top(body: str) -> str:
    return f"""
module top (input logic clk);
    logic n, m;
    logic [3:0] bus;
    source u_s (.o(n));
    empty  u_f ();
    sink   u_t (.i(n));
{body}
endmodule
"""


@pytest.fixture
def load(write_sv):
    def run(body: str = "", allow_missing: bool = True, **options):
        files = write_sv(top=top(body), source=SOURCE, sink=SINK, empty=EMPTY, block=BLOCK)
        return load_design(files, "top", allow_missing=allow_missing, **options)
    return run


def plan(design, *entries, **options):
    return plan_feedthroughs(design, parse_routes(routes(*entries, **options)))


ROUTE = {"net": "n", "via": ["u_f"]}


def test_missing_modules_need_the_option(load):
    with pytest.raises(AbutError) as error:
        load("    block u_b (.clk, .i(1'b0), .o());", allow_missing=False)
    assert "unknown module 'sram'" in str(error.value)
    assert str(error.value).endswith("use --allow-missing-modules")


def test_other_errors_are_still_errors(load):
    with pytest.raises(AbutError) as error:
        load("    pll u_p (.y(undeclared + 1)); none::t x;")
    assert "undeclared" in str(error.value)
    assert "pll" not in str(error.value).replace("pll u_p", "")
    assert "--allow-missing-modules" not in str(error.value)


def test_missing_inside_a_block(load):
    """What is inside a block does not matter, even `.*`, and the block can be routed through."""
    design = load("    block u_b (.clk, .i(1'b0), .o());")
    assert design.missing_modules == ["sram"]
    assert design.missing == {}
    found = plan(design, {"net": "n", "via": ["u_b"]})
    text = rewrite(design, found)
    (block,) = [t for f, t in text.items() if f.name == "block.sv"]
    assert "assign ft_n_out = ft_n_in;" in block
    assert "sram #(.DEPTH(32)) u_mem (.clk, .d(i), .q(o), .*);" in block


@pytest.mark.parametrize("connection", [".a(n)", ".n", "n", ".a({m, n})", ".a(~n)"])
def test_net_that_also_goes_to_a_missing_module(load, connection):
    """abut cannot move that connection, so it reports it and the route has to list its sinks."""
    design = load(f"    pll u_p ({connection});")
    place = "top.sv:8 (u_p, which has no source)"
    with pytest.raises(AbutError) as error:
        plan(design, ROUTE)
    assert f"is read at {place}, which abut cannot reroute" in str(error.value)
    assert '`to = ["u_t"]`' in str(error.value)
    (route,) = plan(design, {**ROUTE, "to": ["u_t"]}).routes
    assert route.not_rerouted == [place]


def test_only_the_bits_that_are_connected_count(load):
    design = load("    source #(4) u_s4 (.o(bus)); sink #(2) u_t2 (.i(bus[1:0]));\n"
                  "    pll u_p (.a(bus[3:2]));")
    assert plan(design, {"net": "bus[1:0]", "via": ["u_f"]}).routes
    with pytest.raises(AbutError, match="u_p, which has no source"):
        plan(design, {"net": "bus", "via": ["u_f"]})


def test_port_that_also_reads_bits_from_a_missing_module(load):
    """The connection is split, and the other bits stay as they were."""
    design = load("    source #(2) u_s2 (.o(bus[1:0])); sink #(4) u_t4 (.i(bus));\n"
                  "    pll u_p (.y(bus[3:2]));")
    text = rewrite(design, plan(design, {"net": "bus[1:0]", "via": ["u_f"]}))
    (new_top,) = [t for f, t in text.items() if f.name == "top.sv"]
    assert "u_t4 (.i({bus[3:2], bus__ft_u_f[1:0]}))" in new_top
    assert "pll u_p (.y(bus[3:2]));" in new_top


def test_net_driven_by_a_missing_module(load):
    design = load("    pll u_p (.y(m));\n    sink u_t2 (.i(m));")
    with pytest.raises(AbutError, match=(
            r"net `m` cannot be routed: it has no driver, unless it is at top.sv:8 \(u_p, which "
            "has no source\\); an empty module with the ports would tell")):
        plan(design, {"net": "m", "via": ["u_f"]})


@pytest.mark.parametrize(("route", "problem"), [
    ({"net": "n", "via": ["u_p"]}, "u_p has no source, so abut cannot add a feedthrough to it"),
    ({"net": "n", "via": ["u_f"], "to": ["u_p"]},
     "u_p has no source, so abut does not know its ports"),
])
def test_routes_that_need_a_missing_module(load, route, problem):
    with pytest.raises(AbutError, match=problem):
        plan(load("    pll u_p (.a(n));"), route)


def test_layout_of_a_missing_module(load):
    with pytest.raises(AbutError, match="module `pll` has no source, so abut cannot edit it"):
        plan(load("    pll u_p ();"), ROUTE, modules=({"name": "pll", "layout": "unique"},))


def test_generate_blocks(load):
    design = load("    if (1) begin : g pll u_p (.a(n)); end\n"
                  "    for (genvar i = 0; i < 2; i++) begin : h pad u_p (.a(m)); end\n"
                  "    if (0) begin : none other u_p (.a(n)); end")
    assert design.missing == {"g.u_p": "pll", "h[0].u_p": "pad", "h[1].u_p": "pad"}
    assert design.missing_modules == ["pad", "pll"]
    assert [u.place for u in design.nets["n"].other_reads] == [
        "top.sv:8 (g.u_p, which has no source)"]


def test_hierarchical_name_in_a_deeper_connection(load):
    """A missing module inside a block can still use a net of the top module."""
    design = load("    inner u_i ();\nendmodule\nmodule inner (); pll u_p (.a(top.n));")
    assert design.missing == {}
    assert [u.place for u in design.nets["n"].other_reads] == [
        "top.sv:10 (u_i.u_p, which has no source)"]


def test_wrapper(load):
    """The same goes for the modules that abut looks inside."""
    design = load("    wrap u_w ();\nendmodule\n"
                  "module wrap (); logic x; source u_s (.o(x)); empty u_f (); sink u_t (.i(x));\n"
                  "    pll u_p (.a(x));", open_modules=["wrap"])
    assert design.missing == {}
    assert design.wrappers["u_w"].missing == {"u_w.u_p": "pll"}
    route = {"net": "u_w.x", "via": ["u_w.u_f"]}
    unique = {"name": "empty", "layout": "unique"}
    with pytest.raises(AbutError, match=r"u_w\.u_p, which has no source"):
        plan(design, route)
    with pytest.raises(AbutError, match=r"u_w\.u_p has no source, so abut does not know"):
        plan(design, {**route, "to": ["u_w.u_p"]})
    assert plan(design, {**route, "to": ["u_w.u_t"]}, modules=(unique,)).feedthroughs
    assert "u_w.u_p (pll)" in notes(design)[-1]


@pytest.mark.parametrize(("body", "problem"), [
    ("    pll u_p (.a(n), .*);", r"u_p connects with `\.\*` at top.sv:8, and module `pll` has no"),
    ("    pll u_p ();\n    sink u_t2 (.i(n & u_p.locked));",
     "`u_p.locked` at top.sv:9 is inside u_p, and module `pll` has no source"),
    ("    pll u_p ();\n    always_comb m = u_p . x[2];", "at top.sv:9 is inside u_p"),
    ("    block u_b (.clk, .i(1'b0), .o());\n    assign m = u_b.g.u_mem.data[0];",
     "`u_b.g.u_mem.data\\[0\\]` at top.sv:9 is inside u_b.g.u_mem, and module `sram`"),
])
def test_uses_of_nets_that_cannot_be_seen(load, body, problem):
    with pytest.raises(AbutError, match=problem):
        load(body)


def test_names_that_only_look_alike(load):
    assert load("    pll u_p ();\n    struct packed {logic x;} u_pq;\n    assign m = u_pq.x;")


def test_defparam(load):
    assert load("    pll u_p ();\n    defparam u_p.WIDTH = 4;").missing == {"u_p": "pll"}


def test_nets_lists_what_it_leaves_out(load):
    design = load("    pll u_p (.a(n), .y(m));\n    sink u_t2 (.i(m));\n"
                  "    source u_s2 (.o(bus[0]));\n    pad u_q (bus[0]);")
    assert [(c.net, c.driver, c.sink) for c in block_connections(design)] == [
        ("n", "u_s", "u_t")]
    assert notes(design) == [
        "n is also read at top.sv:8 (u_p, which has no source)",
        "bus[0] from u_s2 goes to top.sv:11 (u_q, which has no source); blocks it reaches from "
        "there are not listed",
        "blocks without source are not listed, nor are their connections: u_p (pll), u_q (pad)",
    ]


def test_command_line_names_them_every_time(tmp_path, write_sv, capsys):
    files = [str(f) for f in write_sv(
        top=top("    block u_b (.clk, .i(1'b0), .o());\n    pll u_p ();"),
        source=SOURCE, sink=SINK, empty=EMPTY, block=BLOCK)]
    spec = tmp_path / "routes.toml"
    spec.write_text('top = "top"\n[[route]]\nnet = "n"\nvia = ["u_f"]\n')
    for command in (["nets", "-r", str(spec)], ["plan", "-r", str(spec)],
                    ["route", "-r", str(spec), "-o", str(tmp_path / "out")]):
        assert main([*command, "--allow-missing-modules", *files]) == 0
        assert "warning: no source for 2 module(s): pll, sram" in capsys.readouterr().err
    assert main(["plan", "-r", str(spec), *files]) == 2
