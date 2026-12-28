"""Command-line options, including the call OpenROAD-flow-scripts makes."""

import pytest

from abut import __version__
from abut.cli import main
from conftest import EMPTY, EXAMPLES, SINK, SOURCE

EXAMPLE = EXAMPLES / "grid2x2"

TOP = """
module top ();
    logic n;
    source u_s (.o(n));
    empty  u_f ();
    sink   u_t (.i(n));
endmodule
"""


@pytest.fixture
def routes_file(tmp_path):
    path = tmp_path / "routes.toml"
    path.write_text('top = "top"\n[[route]]\nnet = "n"\nvia = ["u_f"]\n')
    return str(path)


def test_openroad_flow_scripts_call(tmp_path):
    """ORFS runs `<script> <args> --out-dir <dir> -- <files>`, one output per input."""
    sources = sorted((EXAMPLE / "rtl").glob("*.sv"))
    out = tmp_path / "surgery"
    out.mkdir()
    assert main(["route", "-r", str(EXAMPLE / "routes.toml"),
                 "--out-dir", str(out), "--", *map(str, sources)]) == 0
    assert sorted(p.name for p in out.iterdir()) == [p.name for p in sources]
    assert "ft_a_to_d_in" in (out / "b.sv").read_text()


def test_version(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == f"abut {__version__}\n"


def test_include_dirs(tmp_path, write_sv, routes_file, capsys):
    inc = tmp_path / "inc"
    inc.mkdir()
    (inc / "width.svh").write_text("`define WIDTH 4\n")
    top = '`include "width.svh"\n' + TOP.replace("logic n", "logic [`WIDTH-1:0] n").replace(
        "source ", "source #(`WIDTH) ").replace("sink ", "sink #(`WIDTH) ")
    sources = [str(p) for p in write_sv(top=top, source=SOURCE, sink=SINK, empty=EMPTY)]

    assert main(["plan", "-r", routes_file, *sources]) == 2
    assert "width.svh" in capsys.readouterr().err
    assert main(["route", "-r", routes_file, "-I", str(inc), "-o", str(tmp_path / "out"),
                 *sources]) == 0
    assert "4 bit(s)" in capsys.readouterr().out
    # The include stays an include.
    assert (tmp_path / "out" / "top.sv").read_text().startswith('`include "width.svh"\n')


def test_missing_include_dir(write_sv, routes_file, capsys):
    sources = [str(p) for p in write_sv(top=TOP, source=SOURCE, sink=SINK, empty=EMPTY)]
    assert main(["plan", "-r", routes_file, "-I", "/no/such/dir", *sources]) == 2
    assert "no such include directory" in capsys.readouterr().err


@pytest.mark.parametrize("args, width", [
    ([], 1),
    (["-D", "WIDE"], 8),
    (["-DWIDE"], 8),
    (["-DWIDE", "-D", "W=3"], 3),
])
def test_defines(write_sv, routes_file, capsys, args, width):
    top = """
    `ifdef WIDE
        `ifndef W
            `define W 8
        `endif
    `else
        `define W 1
    `endif
    """ + TOP.replace("logic n", "logic [`W-1:0] n").replace(
        "source ", "source #(`W) ").replace("sink ", "sink #(`W) ")
    sources = [str(p) for p in write_sv(top=top, source=SOURCE, sink=SINK, empty=EMPTY)]
    assert main(["plan", "-r", routes_file, *args, "--", *sources]) == 0
    assert f"{width} bit(s)" in capsys.readouterr().out


@pytest.mark.parametrize("files, what", [
    ({"top": "`define NET n\n" + TOP.replace(".i(n)", ".i(`NET)")}, "connection to u_t.i"),
    ({"top": "`define CONNS .i(n)\n" + TOP.replace(".i(n)", "`CONNS")}, "connection to u_t.i"),
    ({"top": "`define INST empty u_f ();\n" + TOP.replace("empty  u_f ();", "`INST")},
     "instance u_f"),
    ({"top": "`define INST source u_s (.o(n));\n" + TOP.replace("source u_s (.o(n));", "`INST")},
     "first instance in `top`"),
    ({"empty": '`include "empty.svh"\n'}, "module `empty`"),
    ({"top": TOP.replace("sink   u_t (.i(n));", '`include "inst.svh"')}, "connection to u_t.i"),
])
def test_text_that_cannot_be_edited(tmp_path, write_sv, routes_file, capsys, files, what):
    """Edits inside macros and included files are refused, not misplaced or dropped."""
    (tmp_path / "empty.svh").write_text(EMPTY)
    (tmp_path / "inst.svh").write_text("sink u_t (.i(n));\n")
    sources = write_sv(**({"top": TOP, "source": SOURCE, "sink": SINK, "empty": EMPTY} | files))
    out = tmp_path / "out"
    assert main(["route", "-r", routes_file, "-I", str(tmp_path), "-o", str(out),
                 *map(str, sources)]) == 2
    err = capsys.readouterr().err
    assert what in err and "macro or an included file" in err
    assert not out.exists()


def test_unedited_macros_are_kept(tmp_path, write_sv, routes_file):
    top = "`define NET n\n" + TOP.replace(".o(n)", ".o(`NET)")
    sources = write_sv(top=top, source=SOURCE, sink=SINK, empty=EMPTY)
    out = tmp_path / "out"
    assert main(["route", "-r", routes_file, "-o", str(out), *map(str, sources)]) == 0
    text = (out / "top.sv").read_text()
    assert text.startswith("`define NET n\n") and ".o(`NET)" in text


def test_reads_left_on_the_original_net_are_reported(tmp_path, write_sv, capsys):
    top = TOP.replace("endmodule", "    wire x = ~n;\nendmodule")
    sources = write_sv(top=top, source=SOURCE, sink=SINK, empty=EMPTY)
    path = tmp_path / "routes.toml"
    path.write_text('top = "top"\n[[route]]\nnet = "n"\nvia = ["u_f"]\nto = ["u_t"]\n')
    assert main(["plan", "-r", str(path), *map(str, sources)]) == 0
    assert "not rerouted: n is still read at top.sv:7" in capsys.readouterr().out
