"""Registered feedthroughs: latency, clocks and nets that must stay aligned."""

import pytest

from abut.cli import main
from abut.errors import AbutError

from conftest import SINK, SOURCE, route_to, routes, trace_to_source

BLOCK = """
module block (input logic clk, input logic [1:0] wide, output logic o);
    assign o = clk ^ ^wide;
endmodule
"""
# u_t reads both `data` and `valid`; u_v reads only `valid`.
TOP = """
module top (input logic clk, input logic clk2);
    logic [7:0] data;
    logic       valid;
    source #(8) u_s1 (.o(data));
    source      u_s2 (.o(valid));
    block  u_f (.clk(clk), .wide(), .o());
    block2 u_g (.clk(CLOCK), .wide(), .o());
    both   u_t (.data(data), .valid(valid));
    sink   u_v (.i(valid));
endmodule
"""
BOTH = """
module both (input logic [7:0] data, input logic valid);
endmodule
"""
CLOCKS = ({"name": "block", "clock": "clk"}, {"name": "block2", "clock": "clk"})


@pytest.fixture
def design(write_sv):
    def write(clock="clk"):
        return write_sv(top=TOP.replace("CLOCK", clock), source=SOURCE, sink=SINK, both=BOTH,
                        block=BLOCK, block2=BLOCK.replace("module block", "module block2"))
    return write


def through(net, *blocks, registers=1, **more) -> dict:
    return {"net": net, "via": list(blocks), "registers": registers, **more}


def error(sources, spec, tmp_path, match):
    with pytest.raises(AbutError, match=match):
        route_to(sources, spec, tmp_path / "out")


def test_register_replaces_the_wire(design, tmp_path):
    plan, written, out = route_to(
        design(), routes(through("data", "u_f"), modules=CLOCKS), tmp_path / "out")
    assert plan.routes[0].latency == {"u_t": 1}
    assert trace_to_source(out, "u_t", "data") == ("u_s1", "o")
    text = next(p for p in written if p.name == "block.sv").read_text()
    assert "always_ff @(posedge clk) begin\n        ft_data_out <= ft_data_in;" in text
    assert "assign ft_data_out" not in text


def test_registers_per_block_override_the_route(design, tmp_path):
    entry = through("data", {"instance": "u_f", "registers": 0}, "u_g", registers=2)
    plan, _, _ = route_to(design(), routes(entry, modules=CLOCKS), tmp_path / "out")
    assert [(ft.instance, ft.registers) for ft in plan.feedthroughs] == [("u_f", 0), ("u_g", 2)]
    assert plan.routes[0].latency == {"u_t": 2}


def test_report(design, tmp_path, capsys):
    file = tmp_path / "routes.toml"
    file.write_text("""
top = "top"
[[module]]
name = "block"
clock = "clk"
[[route]]
net = "valid"
to = ["u_t"]
via = ["u_f"]
registers = 1
[[route]]
net = "valid"
to = ["u_v"]
via = ["u_g"]
[[route]]
net = "data"
via = ["u_f"]
""")
    assert main(["plan", "-r", str(file), *map(str, design())]) == 0
    out = capsys.readouterr().out
    assert "valid: u_s2 -> u_f -> u_t, 1 cycle\n" in out
    assert "valid: u_s2 -> u_g -> u_v, 0 cycles\n" in out
    assert "data: u_s1 -> u_f -> u_t\n" in out  # no registers, so nothing to say
    assert "1 bit(s), 1 register(s)" in out
    assert "verify the output" in out


def test_clock_is_needed(design, tmp_path):
    error(design(), routes(through("data", "u_f")), tmp_path, "does not name a clock")


@pytest.mark.parametrize(("clock", "message"), [
    ("ck", "has no port `ck`"),
    ("o", "not connected to a net"),
    ("wide", "not connected to a net"),
])
def test_unusable_clock(design, tmp_path, clock, message):
    spec = routes(through("data", "u_f"), modules=({"name": "block", "clock": clock},))
    error(design(), spec, tmp_path, message)


@pytest.mark.parametrize("port", ["wide", "o"])
def test_clock_must_be_a_one_bit_input(write_sv, tmp_path, port):
    top = f"""
    module top ();
        logic [7:0] n;
        logic [1:0] w;
        logic       x;
        source #(8) u_s (.o(n));
        block u_f (.clk(), .{port}({"w" if port == "wide" else "x"}));
        sink #(8) u_t (.i(n));
    endmodule
    """
    sources = write_sv(top=top, source=SOURCE, sink=SINK, block=BLOCK)
    spec = routes(through("n", "u_f"), modules=({"name": "block", "clock": port},))
    error(sources, spec, tmp_path, "not a one-bit input")


def test_different_clocks_on_one_net(design, tmp_path):
    spec = routes(through("data", "u_f", "u_g"), modules=CLOCKS)
    error(design("clk2"), spec, tmp_path, "`clk` in u_f and `clk2` in u_g")
    # Without a register in one of them, its clock does not matter.
    spec = routes(through("data", {"instance": "u_f", "registers": 0}, "u_g"), modules=CLOCKS)
    route_to(design("clk2"), spec, tmp_path / "ok")


def test_routes_that_share_a_block_must_agree(design, tmp_path):
    spec = routes(through("valid", "u_f", to=["u_t"]),
                  through("valid", "u_f", registers=2, to=["u_v"]), modules=CLOCKS)
    error(design(), spec, tmp_path, r"both 1 and 2 register\(s\) in u_f")


def test_shared_layout_must_agree(write_sv, tmp_path):
    top = """
    module top (input logic clk);
        logic a, b;
        source u_s1 (.o(a));
        source u_s2 (.o(b));
        block  u_f (.clk(clk), .wide(), .o());
        block  u_g (.clk(clk), .wide(), .o());
        sink   u_t1 (.i(a));
        sink   u_t2 (.i(b));
    endmodule
    """
    sources = write_sv(top=top, source=SOURCE, sink=SINK, block=BLOCK)

    def spec(layout):
        return routes(through("a", "u_f", feedthrough="x"),
                      through("b", "u_g", feedthrough="x", registers=2),
                      modules=({"name": "block", "layout": layout, "clock": "clk"},))

    error(sources, spec("shared"), tmp_path, r"needs 2 register\(s\) in u_g, but .* has 1")
    plan, _, _ = route_to(sources, spec("unique"), tmp_path / "unique")
    assert [r.latency for r in plan.routes] == [{"u_t1": 1}, {"u_t2": 2}]


def test_clock_alone_does_not_choose_a_layout(write_sv, tmp_path):
    top = """
    module top (input logic clk);
        logic a;
        source u_s (.o(a));
        block  u_f (.clk(clk), .wide(), .o());
        block  u_g (.clk(clk), .wide(), .o());
        sink   u_t (.i(a));
    endmodule
    """
    sources = write_sv(top=top, source=SOURCE, sink=SINK, block=BLOCK)
    error(sources, routes(through("a", "u_f"), modules=CLOCKS[:1]), tmp_path, "2 instances")


def test_aligned_nets(design, tmp_path):
    aligned = (["data", "valid"],)
    both = through("data", "u_f"), through("valid", "u_g", to=["u_t"])
    # u_v reads valid without data, so its latency does not matter.
    route_to(design(), routes(*both, modules=CLOCKS, aligned=aligned), tmp_path / "ok")
    # A net without a route arrives after 0 cycles.
    route_to(design(), routes(aligned=aligned), tmp_path / "none")
    error(design(), routes(both[0], modules=CLOCKS, aligned=aligned), tmp_path,
          "reach u_t .*`data` after 1, `valid` after 0")


def test_aligned_nets_that_never_meet(design, tmp_path):
    error(design(), routes(aligned=(["data", "nothing"],)), tmp_path, "`nothing` is not in")
    error(design(), routes(aligned=(["data", "clk"],)), tmp_path, "no instance reads `data`")
