"""The types of nets that a feedthrough can and cannot carry."""

import pytest
from pyslang import ast, syntax

from abut.cli import main
from abut.errors import AbutError

from conftest import EMPTY, route_to, routes

PACKAGE = """
package p;
    typedef enum logic [1:0] {IDLE, BUSY} state_t;
    typedef state_t alias_t;
    typedef struct packed {state_t state; logic [5:0] data;} packed_t;
    typedef struct {logic valid; logic [6:0] data;} unpacked_t;
endpackage
"""


@pytest.fixture
def design(write_sv):
    """u_s drives `n` and u_t reads it, all of the given type; `dims` follow the names."""
    def write(type_, dims=""):
        return write_sv(
            a_package=PACKAGE,
            top=f"""
            module top ();
                {type_} n{dims};
                source u_s (.o(n));
                empty  u_f ();
                sink   u_t (.i(n));
            endmodule
            """,
            source=f"module source (output {type_} o{dims});\nendmodule\n",
            sink=f"module sink (input {type_} i{dims});\nendmodule\n",
            empty=EMPTY,
        )
    return write


ROUTE = routes({"net": "n", "via": ["u_f"]})


@pytest.mark.parametrize(("type_", "width"), [
    ("p::packed_t", 8),  # with an enum inside
    ("logic [1:0][3:0]", 8),
    ("logic [0:7]", 8),
    ("logic signed [7:0]", 8),
    ("bit [3:0]", 4),
    ("int", 32),
    ("p::state_t [1:0]", 4),
])
def test_packed_types(design, tmp_path, type_, width):
    file, out = tmp_path / "routes.toml", tmp_path / "out"
    file.write_text('top = "top"\n[[route]]\nnet = "n"\nvia = ["u_f"]\n')
    assert main(["route", "-r", str(file), "-o", str(out), *map(str, design(type_))]) == 0
    assert f"input  logic [{width - 1}:0] ft_n_in" in (out / "empty.sv").read_text()
    # Not read back with abut, which rejects the conversion from `logic` to `int`.
    compilation = ast.Compilation()
    for path in sorted(out.glob("*.sv")):
        compilation.addSyntaxTree(syntax.SyntaxTree.fromFile(str(path)))
    assert not [d for d in compilation.getAllDiagnostics() if d.isError()]


REJECTED = [
    ("p::state_t", "", "it is an enum"),
    ("p::alias_t", "", "it is an enum"),
    ("p::unpacked_t", "", "it is an unpacked struct"),
    ("logic [7:0]", " [2]", "it is an unpacked array"),
    ("p::state_t", " [2]", "it is an unpacked array"),
    ("real", "", "it is a real number"),
    ("shortreal", "", "it is a real number"),
    ("string", "", "it is a string"),
]


@pytest.mark.parametrize(("type_", "dims", "message"), REJECTED)
def test_other_types_are_rejected(design, tmp_path, type_, dims, message):
    with pytest.raises(AbutError, match=message):
        route_to(design(type_, dims), ROUTE, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(("type_", "dims"), [("p::state_t", ""), ("p::unpacked_t", "")])
def test_other_types_can_stay_unrouted(design, tmp_path, type_, dims):
    route_to(design(type_, dims), routes(), tmp_path / "out")


def test_nets_lists_them_with_a_note(design, capsys):
    assert main(["nets", "--top", "top", *map(str, design("logic [7:0]", " [2]"))]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[1].split() == ["n", "16", "u_s", "u_t"]
    assert "note: n cannot take a feedthrough: it is an unpacked array" in out
