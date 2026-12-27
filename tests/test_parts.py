"""Slices, struct fields, concatenations and other parts of nets."""

import pytest
from pyslang import ast, syntax

from abut.cli import main
from abut.errors import AbutError
from abut.frontend import load_design
from abut.parts import NetType, Part, parse_part
from conftest import route_to, routes

BIT = NetType(1)


def vector(left, right, element=BIT, packed=True, problem=None) -> NetType:
    size = abs(left - right) + 1
    return NetType(size * element.width, packed, problem, (left, right), element)


STRUCT = NetType(16, fields=(("valid", 15, BIT), ("data", 0, vector(14, 0))))


@pytest.mark.parametrize(("type_", "text", "part", "canonical"), [
    (vector(7, 0), "", Part(0, 8), ""),
    (vector(7, 0), "[7:0]", Part(0, 8), ""),
    (vector(15, 0), "[7:4]", Part(4, 4), "[7:4]"),
    (vector(15, 0), "[3:3]", Part(3, 1), "[3]"),
    (vector(0, 7), "[0:1]", Part(6, 2), "[0:1]"),
    (vector(11, 4), "[5]", Part(1, 1), "[5]"),
    (vector(1, -2), "[-1]", Part(1, 1), "[-1]"),
    (vector(3, 0, vector(7, 0)), "[2][3:0]", Part(16, 4), "[2][3:0]"),
    (vector(3, 0, vector(7, 0)), "[2:1]", Part(8, 16), "[2:1]"),
    (STRUCT, ".valid", Part(15, 1), ".valid"),
    (STRUCT, ".data[3]", Part(3, 1), ".data[3]"),
    (vector(1, 0, STRUCT), "[1].valid", Part(31, 1), "[1].valid"),
    (vector(0, 1, vector(7, 0), packed=False), "[1]", Part(0, 8), "[1]"),
    # The only element of an unpacked array is not the same as the array.
    (vector(0, 0, vector(7, 0), packed=False), "[0]", Part(0, 8), "[0]"),
    (vector(7, 0), "[8]", None, None),
    (vector(7, 0), "[8:1]", None, None),
    (vector(7, 0), ".data", None, None),
    (STRUCT, "[3]", None, None),
    (STRUCT, ".other", None, None),
    (BIT, "[0]", None, None),
])
def test_part_of_a_type(type_, text, part, canonical):
    name, steps = parse_part(f"n{text}")
    assert name == "n"
    assert type_.locate(steps) == part
    if part:
        assert type_.describe(part)[0] == canonical


def test_bits_that_no_select_has():
    two_fields = NetType(16, fields=(("a", 8, vector(7, 0)), ("b", 0, vector(7, 0))))
    assert two_fields.describe(Part(3, 8)) is None


@pytest.mark.parametrize("text", ["", "[3]", "n[", "n[a]", "n[3:0", "n.", "n[1:2:3]", "n x"])
def test_malformed_parts(text):
    assert parse_part(text) is None


PACKAGE = """
package p;
    typedef enum logic [1:0] {IDLE, BUSY} state_t;
    typedef struct packed {logic valid; state_t state; logic [4:0] data;} req_t;
    typedef struct {logic valid; logic [6:0] data;} unpacked_t;
endpackage
"""


@pytest.fixture
def design(write_sv):
    """A top module with `body`, and one module for each of `ports`.

    Each module is named after its instance: `u_x (...)` is an instance of `x`.
    """
    def write(body, **ports):
        modules = "".join(f"module {name} ({ports_});\nendmodule\n"
                          for name, ports_ in ports.items())
        return write_sv(a_package=PACKAGE, blocks=modules + "module f (); endmodule\n"
                        "module g (); endmodule\n",
                        top=f"module top (input logic x);\n{body}\nendmodule\n")
    return write


def top_text(written) -> str:
    return next(p for p in written if p.name == "top.sv").read_text()


def check_valid(written) -> None:
    compilation = ast.Compilation()
    for path in written:
        compilation.addSyntaxTree(syntax.SyntaxTree.fromFile(str(path)))
    errors = [str(d.code) for d in compilation.getAllDiagnostics() if d.isError()]
    assert errors == []


def error(sources, spec, tmp_path, match):
    with pytest.raises(AbutError, match=match):
        route_to(sources, spec, tmp_path / "out")


# Two blocks that drive a bus and two that read it, in different pieces.
BUS = """
    localparam int W = 8;
    logic [15:0] bus;
    lo u_lo (.o(bus[W-1:0]));
    hi u_hi (.o(bus[W+:8]));
    f  u_f ();
    g  u_g ();
    a  u_a (.i(bus[3:0]), .j(bus[15:8]));
    b  u_b (.i({bus[7:4], bus[15:12]}));
"""
BUS_PORTS = {
    "lo": "output logic [7:0] o", "hi": "output logic [7:0] o",
    "a": "input logic [3:0] i, input logic [7:0] j", "b": "input logic [7:0] i",
}


def test_connections_are_read_as_parts(design):
    bus = load_design(design(BUS, **BUS_PORTS), "top").nets["bus"]
    assert [(c.instance, c.port, bus.type.describe(c.part)[0]) for c in bus.connections] == [
        ("u_lo", "o", "[7:0]"), ("u_hi", "o", "[15:8]"), ("u_a", "i", "[3:0]"),
        ("u_a", "j", "[15:8]"), ("u_b", "i", "[7:4]"), ("u_b", "i", "[15:12]"),
    ]
    assert not bus.other_reads and not bus.other_drivers


@pytest.mark.parametrize("connection", [
    "~n", "n & 8'h0f", "n[s]", "s ? n : 8'h00", "n + 8'd1",
])
def test_logic_in_a_connection_is_left_alone(design, tmp_path, connection):
    body = f"""
    logic [7:0] n; logic s;
    s u_s (.o(n), .s(s));
    f u_f ();
    a u_a (.i({connection}));
    b u_b (.i(n));
    """
    sources = design(body, s="output logic [7:0] o, output logic s",
                     a="input logic [7:0] i", b="input logic [7:0] i")
    plan, written, _ = route_to(
        sources, routes({"net": "n", "via": ["u_f"], "to": ["u_b"]}), tmp_path / "out")
    assert plan.routes[0].not_rerouted == ["top.sv:6"]
    assert f".i({connection})" in top_text(written)
    error(sources, routes({"net": "n", "via": ["u_f"]}), tmp_path, "read at top.sv:6")
    error(sources, routes({"net": "n", "via": ["u_f"], "to": ["u_a"]}), tmp_path, "no sink on u_a")


def test_constants_need_no_net(design, tmp_path):
    body = """
    localparam p::req_t R = '0;
    a u_a (.i(8'(3)), .j(R.data), .k('{default: 1'b0}), .l({4{1'b1}}));
    """
    sources = design(body, a="input logic [7:0] i, input logic [4:0] j, "
                             "input logic k [2], input logic [3:0] l")
    route_to(sources, routes(), tmp_path / "out")


def test_whole_net_with_sinks_that_read_parts(design, tmp_path):
    body = """
    p::req_t req;
    s u_s (.o(req));
    f u_f ();
    a u_a (.v(req.valid), .s(req.state), .d({req.data[4:3], x, req.data[0]}));
    b u_b (.i(16'(req)), .j(req));
    """
    sources = design(body, s="output p::req_t o",
                     a="input logic v, input p::state_t s, input logic [3:0] d",
                     b="input logic [15:0] i, input p::req_t j")
    plan, written, _ = route_to(sources, routes({"net": "req", "via": ["u_f"]}), tmp_path / "out")
    text = top_text(written)
    assert "p::req_t req__ft_u_f;" in text  # not a plain vector, which has no fields
    assert ".v(req__ft_u_f.valid), .s(req__ft_u_f.state)" in text
    assert ".d({req__ft_u_f.data[4:3], x, req__ft_u_f.data[0]})" in text
    assert ".i(16'(req__ft_u_f)), .j(req__ft_u_f)" in text
    assert [ft.width for ft in plan.feedthroughs] == [8]
    check_valid(written)


def test_route_for_a_part(design, tmp_path):
    spec = routes({"net": "bus[15:8]", "via": ["u_f", "u_g"], "to": ["u_b"]},
                  {"net": "bus[7:0]", "via": ["u_f"], "to": ["u_a"]})
    plan, written, _ = route_to(design(BUS, **BUS_PORTS), spec, tmp_path / "out")
    text = top_text(written)
    assert ".ft_bus_15_8_in(bus[15:8]), .ft_bus_15_8_out(bus__ft_u_f[15:8])" in text
    assert ".ft_bus_7_0_in(bus[7:0]), .ft_bus_7_0_out(bus__ft_u_f[7:0])" in text
    assert ".ft_bus_15_8_in(bus__ft_u_f[15:8]), .ft_bus_15_8_out(bus__ft_u_g[15:8])" in text
    assert ".i(bus__ft_u_f[3:0]), .j(bus[15:8])" in text  # j is not on its route
    assert ".i({bus[7:4], bus__ft_u_g[15:12]})" in text
    assert text.count("logic [15:0] bus__ft_u_f;") == 1  # the two routes share it
    assert [ft.width for ft in plan.feedthroughs] == [8, 8, 8]
    check_valid(written)


@pytest.mark.parametrize(("net", "port"), [
    ("mem[1]", "ft_mem_1_in"), ("u.data", "ft_u_data_in"), ("r[1].valid", "ft_r_1_valid_in"),
])
def test_parts_of_other_types(design, tmp_path, net, port):
    body = f"""
    logic [6:0] mem [2]; p::unpacked_t u; p::req_t [1:0] r;
    s u_s (.o({net}));
    f u_f ();
    a u_a (.i({net}));
    """
    width = "" if net.endswith("valid") else "[6:0]"
    sources = design(body, s=f"output logic {width} o", a=f"input logic {width} i")
    _, written, _ = route_to(sources, routes({"net": net, "via": ["u_f"]}), tmp_path / "out")
    assert f".{port}({net})" in top_text(written)
    check_valid(written)


def test_block_can_read_other_bits_than_it_passes_on(design, tmp_path):
    body = """
    logic [15:0] bus;
    s u_s (.o(bus));
    m u_m (.i(bus[15:8]));
    a u_a (.i(bus[7:0]));
    """
    ports = {"s": "output logic [15:0] o", "m": "input logic [7:0] i", "a": "input logic [7:0] i"}
    sources = design(body, **ports)
    route_to(sources, routes({"net": "bus[7:0]", "via": ["u_m"]}), tmp_path / "ok")
    error(sources, routes({"net": "bus", "via": ["u_m"], "to": ["u_a"]}), tmp_path,
          "passes through u_m, which also reads it")


@pytest.mark.parametrize(("entries", "message"), [
    ([{"net": "bus", "via": ["u_f"]}],
     r"u_lo drives `bus\[7:0\]`, u_hi drives `bus\[15:8\]`.*route those parts"),
    ([{"net": "bus[16:0]", "via": ["u_f"]}], "no such part"),
    ([{"net": "bus[W:0]", "via": ["u_f"]}], "is not in the top module"),
    ([{"net": "but[7:0]", "via": ["u_f"]}], "`but` is not in the top module"),
    ([{"net": "bus[2:0]", "via": ["u_f"]}], r"u_a.i also reads other bits, as `bus\[3:0\]`"),
    ([{"net": "bus[3:0]", "via": ["u_f"], "to": ["u_b"]}], "no sink on u_b"),
    ([{"net": "bus[3:0]", "via": ["u_f"]}, {"net": "bus[7:0]", "via": ["u_g"]}],
     r"another route already goes to u_a.i"),
    ([{"net": "bus[7:0]", "via": ["u_f"], "to": ["u_b"]},
      {"net": "bus[3:0]", "via": ["u_f"], "to": ["u_a"]}],
     "both take some of the same bits through u_f"),
])
def test_impossible_routes(design, tmp_path, entries, message):
    error(design(BUS, **BUS_PORTS), routes(*entries), tmp_path, message)


def test_the_same_part_written_differently(design, tmp_path):
    body = """
    logic [7:0] n;
    s u_s (.o(n));
    f u_f ();
    a u_a (.i(n));
    b u_b (.i(n[7:0]));
    """
    sources = design(body, s="output logic [7:0] o", a="input logic [7:0] i",
                     b="input logic [7:0] i")
    spec = routes({"net": "n[7:0]", "via": ["u_f"], "to": ["u_a"]},
                  {"net": "n", "via": ["u_f"], "to": ["u_b"]})
    plan, written, _ = route_to(sources, spec, tmp_path / "out")
    assert [ft.name for ft in plan.feedthroughs] == ["n"]
    check_valid(written)


def test_enum_field(design, tmp_path):
    body = """
    p::req_t req;
    s u_s (.o(req));
    f u_f ();
    a u_a (.i(req.state));
    """
    sources = design(body, s="output p::req_t o", a="input p::state_t i")
    for net, connection in ("req.state", "({req__ft_u_f.state})"), ("req", "(req__ft_u_f)"):
        _, written, _ = route_to(sources, routes({"net": net, "via": ["u_f"]}), tmp_path / "out")
        assert f"_out{connection}" in top_text(written)
        check_valid(written)


def test_interfaces_are_rejected(write_sv, tmp_path):
    sources = write_sv(top="""
    interface bus_if; logic v; endinterface
    module a (bus_if i); endmodule
    module b (input logic i); endmodule
    module top (); bus_if u_i (); CONNECTED endmodule
    """)
    text = sources[0].read_text()
    sources[0].write_text(text.replace("CONNECTED", "a u_a (.i(u_i));"))
    error(sources, routes(), tmp_path, "u_a.i: interfaces are not supported")
    sources[0].write_text(text.replace("CONNECTED", "b u_b (.i(u_i.v));"))
    error(sources, routes(), tmp_path, "u_b.i: `u_i.v` is not declared in the top module")


# New nets repeat a declaration, so they must come after whatever it depends on.
def test_declarations(design, tmp_path):
    body = """
    g u_g ();
    localparam int W = 4;
    wire signed [W-1:0] n, m;  // two nets
    logic [W-1:0] k;
    s u_s (.o(n), .p(k));
    f u_f ();
    a u_a (.i(n), .j(k));
    """
    sources = design(body, s="output logic signed [3:0] o, output logic [3:0] p",
                     a="input logic signed [7:0] i, input logic [3:0] j")
    spec = routes({"net": "n", "via": ["u_f"]}, {"net": "k", "via": ["u_f"]})
    _, written, _ = route_to(sources, spec, tmp_path / "out")
    text = top_text(written)
    assert "logic signed [W-1:0] n__ft_u_f;" in text  # still sign-extended to 8 bits
    assert text.index("n, m;  // two nets\n") < text.index("n__ft_u_f;") < text.index("k;\n")
    check_valid(written)
    error(sources, routes({"net": "n", "via": ["u_g"]}), tmp_path, "declared after u_g")


@pytest.mark.parametrize("type_", [
    "struct packed {enum logic {A, B} e; logic v;}", "`REQ", "wire `REQ", "var `REQ",
])
def test_declarations_that_cannot_be_repeated(design, tmp_path, type_):
    body = f"""
    `define REQ p::req_t
    {type_} n;
    s u_s (.o(n));
    f u_f ();
    a u_a (.i(n));
    """
    sources = design(body, s="output logic [7:0] o" if "`" in type_ else "output logic [1:0] o",
                     a="input logic [7:0] i" if "`" in type_ else "input logic [1:0] i")
    error(sources, routes({"net": "n", "via": ["u_f"]}), tmp_path, "cannot be repeated")


STRUCT_TOP = """
    logic clk;
    logic [1:0] clks;
    p::req_t req;
    s u_s (.o(req), .c(clks));
    r u_r (.clk(clks[1]));
    a u_a (.v(req.valid), .d(req.data));
"""
STRUCT_PORTS = {"s": "output p::req_t o, output logic [1:0] c", "r": "input logic clk",
                "a": "input logic v, input logic [4:0] d"}
CLOCK = ({"name": "r", "clock": "clk"},)


def test_parts_in_different_cycles(design, tmp_path, capsys):
    sources = design(STRUCT_TOP, **STRUCT_PORTS)
    data = {"net": "req.data", "via": ["u_r"], "registers": 1}
    valid = {"net": "req.valid", "via": ["u_r"], "registers": 1}
    warning = "u_a reads parts of `req` in different cycles: req.valid after 0, req.data after 1"

    plan, _, _ = route_to(sources, routes(data, modules=CLOCK), tmp_path / "skewed")
    assert plan.warnings == [warning]
    plan, _, _ = route_to(sources, routes(data, valid, modules=CLOCK), tmp_path / "equal")
    assert plan.warnings == []

    aligned = (["req.data", "req.valid"],)
    route_to(sources, routes(data, valid, modules=CLOCK, aligned=aligned), tmp_path / "aligned")
    error(sources, routes(data, modules=CLOCK, aligned=aligned), tmp_path,
          "reach u_a .*`req.data` after 1, `req.valid` after 0")
    error(sources, routes(aligned=(["req.data", "req.other"],)), tmp_path, "aligned.*no such part")

    file = tmp_path / "routes.toml"
    file.write_text('top = "top"\n[[module]]\nname = "r"\nclock = "clk"\n'
                    '[[route]]\nnet = "req.data"\nvia = ["u_r"]\nregisters = 1\n')
    assert main(["plan", "-r", str(file), *map(str, sources)]) == 0
    captured = capsys.readouterr()
    assert captured.err == f"warning: {warning}\n"
    assert "req.data: u_s -> u_r -> u_a, 1 cycle\n" in captured.out


def test_nets_lists_parts(design, capsys, tmp_path):
    body = BUS + "    w u_w (.i(bus));\n"
    sources = [str(p) for p in design(body, w="input logic [15:0] i", **BUS_PORTS)]
    file = tmp_path / "routes.toml"
    file.write_text('top = "top"\n[[route]]\nnet = "bus[15:8]"\nvia = ["u_f"]\nto = ["u_a"]\n')
    assert main(["nets", "-r", str(file), *sources]) == 0
    out = capsys.readouterr().out
    assert [line.split() for line in out.splitlines()[1:7]] == [
        ["bus[3:0]", "4", "u_lo", "u_a", "-"],
        ["bus[7:4]", "4", "u_lo", "u_b", "-"],
        ["bus[7:0]", "8", "u_lo", "u_w", "-"],
        ["bus[15:8]", "8", "u_hi", "u_a", "u_f"],
        ["bus[15:12]", "4", "u_hi", "u_b", "-"],
        ["bus[15:8]", "8", "u_hi", "u_w", "-"],
    ]
    assert "note: bus[7:0] cannot take a feedthrough to u_w, which reads it as part of `bus`" in out
    assert "note: bus[3:0]" not in out


@pytest.mark.parametrize(("type_", "select", "expected"), [
    ("logic [0:7]", "[0:3]", "logic[0:7]"),
    ("logic [11:4]", "[7:4]", "logic[11:4]"),
    ("logic signed [3:0][1:0]", "[1:0]", "logic signed[3:0][1:0]"),
])
def test_vector_declared_by_a_macro(design, tmp_path, type_, select, expected):
    body = f"""
    `define DECLARE {type_} n;
    `DECLARE
    s u_s (.o(n));
    f u_f ();
    a u_a (.i(n{select}));
    """
    sources = design(body, s="output logic [7:0] o", a="input logic [3:0] i")
    _, written, _ = route_to(sources, routes({"net": "n", "via": ["u_f"]}), tmp_path / "out")
    assert f"{expected} n__ft_u_f;" in top_text(written)
    check_valid(written)


def test_sink_that_reads_a_bus_with_two_drivers(design, tmp_path):
    body = BUS + "    w u_w (.i(CONNECTED));\n"
    entry = {"net": "bus[7:0]", "via": ["u_f"], "to": ["u_w"]}
    ports = {"w": "input logic [15:0] i", **BUS_PORTS}
    error(design(body.replace("CONNECTED", "bus"), **ports), routes(entry), tmp_path,
          "u_w.i also reads other bits, as `bus`")
    sources = design(body.replace("CONNECTED", "{bus[15:8], bus[7:0]}"), **ports)
    _, written, _ = route_to(sources, routes(entry), tmp_path / "out")
    assert ".i({bus[15:8], bus__ft_u_f[7:0]})" in top_text(written)
