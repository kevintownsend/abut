"""Reading a design from file lists (`-f` and `-F`), and from the libraries they name."""

from pathlib import Path

import pytest

from abut.cli import main
from abut.errors import AbutError
from abut.filelist import read_file_list
from abut.frontend import load_design
from conftest import EMPTY, SINK, SOURCE

TOP = """
module top ();
    logic [`WIDTH-1:0] n;
    source #(`WIDTH) u_s (.o(n));
    empty u_f ();
    sink #(`WIDTH) u_t (.i(n));
endmodule
"""
FILES = {"top": TOP, "source": SOURCE, "sink": SINK, "empty": EMPTY}


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A design in `rtl/`, a routes file, and the current directory next to them."""
    (tmp_path / "rtl").mkdir()
    for name, text in FILES.items():
        (tmp_path / "rtl" / f"{name}.sv").write_text(text)
    (tmp_path / "routes.toml").write_text(
        'top = "top"\n[[route]]\nnet = "n"\nvia = ["u_f"]\n')
    monkeypatch.chdir(tmp_path)
    return tmp_path


def read(text: str, relative: bool = False):
    Path("lists").mkdir(exist_ok=True)
    path = Path("lists/design.f")
    path.write_text(text)
    return read_file_list(path, relative)


def names(paths) -> list[str]:
    return [str(p) for p in paths]


def test_route_from_a_list(project, capsys):
    Path("design.f").write_text("+define+WIDTH=4\nrtl/top.sv rtl/source.sv\nrtl/sink.sv\n")
    # Files on the command line are added to those in the list.
    assert main(["route", "-r", "routes.toml", "-f", "design.f", "-o", "out",
                 "rtl/empty.sv"]) == 0
    assert "4 bit(s)" in capsys.readouterr().out
    assert sorted(names(Path("out").iterdir())) == [
        "out/empty.sv", "out/sink.sv", "out/source.sv", "out/top.sv"]


def test_paths_are_relative_to_the_list_with_capital_f(project, capsys):
    Path("rtl/design.f").write_text("+define+WIDTH=2\ntop.sv source.sv sink.sv empty.sv\n")
    assert main(["nets", "--top", "top", "-F", "rtl/design.f"]) == 0
    assert "n       2  u_s   u_t" in capsys.readouterr().out
    assert main(["nets", "--top", "top", "-f", "rtl/design.f"]) == 2
    assert "rtl/design.f:2: no such file: top.sv" in capsys.readouterr().err


def test_no_sources(project, capsys):
    with pytest.raises(SystemExit):
        main(["nets", "--top", "top"])
    assert "source files are missing" in capsys.readouterr().err


def test_everything_a_list_can_have(project, monkeypatch):
    monkeypatch.setenv("RTL", "rtl")
    Path("inc a").mkdir()
    Path("lib").mkdir()
    sources = read(r"""
        // a comment    # another
        # rtl/none.sv
        /* rtl/none.sv
           rtl/none.sv */
        +incdir+rtl+lib  "+incdir+inc a"  -I rtl -Ilib
        +define+A+B=32'h10  -D C=1 -DD  +define+S=\"text\"
        +libext+.vlib+.v
        -v rtl/sink.sv
        -y lib
        $RTL/top.sv ${RTL}/source.sv $(RTL)/empty.sv  // the rest is a comment: rtl/none.sv
    """)
    assert names(sources.files) == ["rtl/top.sv", "rtl/source.sv", "rtl/empty.sv"]
    assert names(sources.include_dirs) == ["rtl", "lib", "inc a", "rtl", "lib"]
    assert sources.defines == ["A", "B=32'h10", "C=1", "D", 'S="text"']
    assert sources.library_extensions == [".vlib", ".v"]
    assert names(sources.library_files) == ["rtl/sink.sv"]
    assert names(sources.library_dirs) == ["lib"]


def test_comments_start_only_where_a_word_does(project):
    assert names(read("rtl//top.sv").files) == ["rtl/top.sv"]
    Path("rtl/a#1.sv").write_text("")
    assert names(read("rtl/a#1.sv").files) == ["rtl/a#1.sv"]


def test_lines_can_continue(project):
    assert read("-D \\\nA rtl/top.sv \\\n rtl/sink.sv").defines == ["A"]


def test_directories_that_do_not_exist_are_left_out(project):
    sources = read("+incdir+none+rtl\n-y none\n-I none")
    assert names(sources.include_dirs) == ["rtl"]
    assert sources.library_dirs == []


def test_nested_lists(project):
    Path("rtl/sub").mkdir()
    Path("rtl/sub/here.f").write_text("../top.sv\n-f more.f\n")
    Path("rtl/sub/more.f").write_text("../source.sv\n")
    Path("rtl/cwd.f").write_text("rtl/sink.sv\n")
    sources = read("-F rtl/sub/here.f\n-f rtl/cwd.f\nrtl/empty.sv\n")
    # A list named by -f goes on with the paths of the list that names it.
    assert [p.resolve().name for p in sources.files] == [
        "top.sv", "source.sv", "sink.sv", "empty.sv"]


@pytest.mark.parametrize(("text", "problem"), [
    ("rtl/top.sv\n\nrtl/none.sv", "lists/design.f:3: no such file: rtl/none.sv"),
    ("-v rtl/none.sv", "lists/design.f:1: no such file: rtl/none.sv"),
    ("-f lists/none.f", "cannot read file list lists/none.f: No such file or directory"),
    ("-f lists/design.f", "file list lists/design.f includes itself"),
    ("rtl/top.sv\n-timescale=1ns/1ps", "lists/design.f:2: abut does not know `-timescale=1ns"),
    ("-full64", "abut does not know `-full64`"),
    ("+lint=all", r"abut does not know `\+lint=all`"),
    ("/* a\n\n*/ $ABUT_NONE/a.sv", "design.f:3: the environment variable ABUT_NONE is not set"),
    ('rtl/top.sv\n"rtl/sink.sv', "design.f:2: a quote or a comment has no end"),
    ("rtl/top.sv\n/* rtl/sink.sv", "design.f:2: a quote or a comment has no end"),
    ("rtl/top.sv\n-y", "design.f:2: `-y` needs a value"),
])
def test_bad_lists(project, text, problem):
    with pytest.raises(AbutError, match=problem):
        read(text)


def test_a_file_can_be_listed_twice(project):
    sources = read("+define+WIDTH=1 rtl/top.sv rtl/source.sv rtl/sink.sv rtl/empty.sv\n"
                   "rtl/../rtl/sink.sv -v rtl/sink.sv")
    assert len(load_design(sources, "top").files) == 4


def test_libraries(project, capsys):
    """Only the modules that are used are read from a directory."""
    Path("lib").mkdir()
    Path("rtl/empty.sv").rename("lib/empty.vlib")
    Path("lib/unused.sv").write_text("this is not SystemVerilog")
    Path("cells.v").write_text(SINK + "module other (); endmodule\n")
    Path("design.f").write_text(
        "+define+WIDTH=4 rtl/top.sv rtl/source.sv -v cells.v -y lib +libext+.vlib\n")
    assert main(["route", "-r", "routes.toml", "-f", "design.f", "-o", "out"]) == 0
    assert "feedthrough in u_f (empty)" in capsys.readouterr().out
    assert sorted(names(Path("out").iterdir())) == [
        "out/cells.v", "out/empty.vlib", "out/source.sv", "out/top.sv"]
    assert "ft_n_in" in Path("out/empty.vlib").read_text()


def test_symbolic_links_keep_their_names(project):
    """Some version control tools fill a workspace with links to a store."""
    Path("store").mkdir()
    Path("lib").mkdir()
    for i, (name, folder) in enumerate({"top": "rtl", "sink": "rtl", "empty": "lib"}.items()):
        Path(f"rtl/{name}.sv").rename(f"store/{i}")
        Path(f"{folder}/{name}.sv").symlink_to(Path(f"store/{i}").resolve())
    Path("design.f").write_text("+define+WIDTH=4 rtl/top.sv rtl/source.sv rtl/sink.sv -y lib")
    assert main(["route", "-r", "routes.toml", "-f", "design.f", "-o", "out"]) == 0
    assert sorted(names(Path("out").iterdir())) == [
        "out/empty.sv", "out/sink.sv", "out/source.sv", "out/top.sv"]


def test_file_that_ends_with_an_include(project):
    Path("inc").mkdir()
    Path("inc/body.svh").write_text(EMPTY)
    Path("rtl/empty.sv").write_text('`include "body.svh"')
    sources = read("+define+WIDTH=1 +incdir+inc rtl/top.sv rtl/source.sv rtl/sink.sv rtl/empty.sv")
    assert [f.name for f in load_design(sources, "top").files] == [
        "top.sv", "source.sv", "sink.sv", "empty.sv"]
