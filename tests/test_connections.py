"""`abut nets`: the connections between blocks."""

import pytest

from abut.cli import main
from conftest import EMPTY, EXAMPLES, SINK, SOURCE

GRID = EXAMPLES / "grid2x2"
GRID_SOURCES = [str(p) for p in sorted((GRID / "rtl").glob("*.sv"))]


def nets(capsys, *args) -> list[list[str]]:
    assert main(["nets", *map(str, args)]) == 0
    return [line.split() for line in capsys.readouterr().out.splitlines()]


def test_grid2x2(capsys):
    # Not clk or the outputs: they connect to ports of the top, not to another block.
    assert nets(capsys, "--top", "top", *GRID_SOURCES) == [
        ["net", "bits", "from", "to"],
        ["a_to_b", "1", "u_a", "u_b"],
        ["a_to_d", "8", "u_a", "u_d"],
        ["2", "net(s)", "between", "blocks,", "2", "connection(s)"],
        ["7", "connection(s)", "to", "the", "top", "module's", "ports", "not", "listed;",
         "--ports", "lists", "them"],
    ]


def test_routes_are_shown(capsys):
    lines = nets(capsys, "-r", GRID / "routes.toml", *GRID_SOURCES)
    assert lines[:3] == [
        ["net", "bits", "from", "to", "via"],
        ["a_to_b", "1", "u_a", "u_b", "-"],
        ["a_to_d", "8", "u_a", "u_d", "u_b"],
    ]


def test_top_is_needed(capsys):
    with pytest.raises(SystemExit):
        main(["nets", *GRID_SOURCES])
    assert "--top or --routes" in capsys.readouterr().err


def test_several_sinks_and_notes(write_sv, capsys, tmp_path):
    top = """
    module top (output logic z);
        wire  m;
        logic n, alone;
        source u_s1 (.o(n));
        source u_s2 (.o(m));
        source u_s4 (.o(m));
        source u_s3 (.o(alone));
        empty  u_f ();
        sink   u_t1 (.i(n));
        sink   u_t2 (.i(n));
        sink   u_t3 (.i(m));
        assign z = n;
    endmodule
    """
    sources = write_sv(top=top, source=SOURCE, sink=SINK, empty=EMPTY)
    assert main(["nets", "--top", "top", *map(str, sources)]) == 0
    out = capsys.readouterr().out
    assert [line.split() for line in out.splitlines()][1:4] == [
        ["n", "1", "u_s1", "u_t1"], ["n", "1", "u_s1", "u_t2"], ["m", "1", "u_s2", "u_t3"]]
    assert "2 net(s) between blocks, 4 connection(s)" in out
    assert "note: n is also read at" in out
    assert "note: m cannot take a feedthrough: it has 2 instance drivers" in out

    # Only the sinks that a route goes to are shown with it.
    routes = tmp_path / "routes.toml"
    routes.write_text('top = "top"\n[[route]]\nnet = "n"\nvia = ["u_f"]\nto = ["u_t2"]\n')
    lines = nets(capsys, "-r", routes, *sources)
    assert [line[-1] for line in lines[1:4]] == ["-", "u_f", "-"]


def test_no_connections(write_sv, capsys):
    sources = write_sv(top="module top ();\n    empty u_f ();\nendmodule\n", empty=EMPTY)
    assert nets(capsys, "--top", "top", *sources)[-1][:2] == ["0", "net(s)"]


SOURCE4 = "module source4 (output logic [3:0] o);\n    assign o = 4'd3;\nendmodule\n"
SINK4 = "module sink4 (input logic [3:0] i);\nendmodule\n"


def notes(capsys, sources) -> list[str]:
    assert main(["nets", "--top", "top", *map(str, sources)]) == 0
    lines = capsys.readouterr().out.splitlines()
    return [line.removeprefix("note: ") for line in lines if line.startswith("note: ")]


def test_nets_joined_by_an_assign_are_noted(write_sv, capsys, tmp_path):
    top = """module top ();
    logic [3:0] a, b;
    source4 u_a (.o(a));
    empty   u_f ();
    assign b = a;
    sink4   u_b (.i(b));
endmodule
"""
    sources = write_sv(top=top, source4=SOURCE4, sink4=SINK4, empty=EMPTY)
    assert notes(capsys, sources) == [
        "a from u_a goes to logic or a generate block at top.sv:5; "
        "blocks it reaches from there are not listed"
    ]

    # Routing the net still stops.
    routes = tmp_path / "routes.toml"
    routes.write_text('top = "top"\n[[route]]\nnet = "a"\nvia = ["u_f"]\n')
    assert main(["plan", "-r", str(routes), *map(str, sources)]) == 2
    assert "net `a` has no sinks to route to: it is read at top.sv:5" in capsys.readouterr().err


def test_only_the_bits_that_are_left_out_are_noted(write_sv, capsys):
    top = """module top ();
    logic [7:0] bus;
    logic [3:0] b;
    source4 u_a (.o(bus[3:0]));
    source4 u_b (.o(bus[7:4]));
    sink4   u_c (.i(bus[3:0]));
    assign b = bus[7:4];
    sink4   u_d (.i(b));
endmodule
"""
    (note,) = notes(capsys, write_sv(top=top, source4=SOURCE4, sink4=SINK4))
    assert note.startswith("bus[7:4] from u_b goes to logic or a generate block at top.sv:7;")


def test_blocks_in_generate_blocks_are_noted(write_sv, capsys):
    top = """module top ();
    logic [3:0] a, b;
    source4 u_a (.o(a));
    for (genvar i = 0; i < 3; i++) begin : g_row
        sink4 u_c (.i(a));
    end
    if (1) begin : g_on
        source4 u_d (.o(b));
    end else begin : g_off
        source4 u_off (.o(b));
    end
    sink4 u_b (.i(b));
endmodule
"""
    reads, blocks = notes(capsys, write_sv(top=top, source4=SOURCE4, sink4=SINK4))
    assert reads.startswith("a from u_a goes to logic or a generate block at top.sv:5;")
    assert blocks == ("blocks in generate blocks are not listed, nor are their connections: "
                      "u_c at top.sv:5, u_d at top.sv:8")


def test_inouts_are_noted(write_sv, capsys):
    pad = "module pad (inout wire p);\nendmodule\n"
    top = """module top ();
    wire shared, alone;
    wire [1:0] apart;
    pad u_a (.p(shared));
    pad u_b (.p(shared));
    pad u_c (.p(alone));
    pad u_d (.p(apart[0]));
    pad u_e (.p(apart[1]));
endmodule
"""
    assert notes(capsys, write_sv(top=top, pad=pad)) == [
        "shared joins u_a, u_b through inout ports; this is not listed"
    ]


def test_nothing_to_note(capsys):
    assert notes(capsys, GRID_SOURCES) == []
