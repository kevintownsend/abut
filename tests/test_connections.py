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
    module top (output logic m, output logic z);
        logic n, alone;
        source u_s1 (.o(n));
        source u_s2 (.o(m));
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
    assert "2 net(s) between blocks, 3 connection(s)" in out
    assert "note: n is also read at" in out
    assert "note: m cannot take a feedthrough: it connects to a top-level port" in out

    # Only the sinks that a route goes to are shown with it.
    routes = tmp_path / "routes.toml"
    routes.write_text('top = "top"\n[[route]]\nnet = "n"\nvia = ["u_f"]\nto = ["u_t2"]\n')
    lines = nets(capsys, "-r", routes, *sources)
    assert [line[-1] for line in lines[1:4]] == ["-", "u_f", "-"]


def test_no_connections(write_sv, capsys):
    sources = write_sv(top="module top ();\n    empty u_f ();\nendmodule\n", empty=EMPTY)
    assert nets(capsys, "--top", "top", *sources)[-1][:2] == ["0", "net(s)"]
