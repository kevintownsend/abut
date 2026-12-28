"""Lint the routed RTL with Verilator and check that it simulates like the input.

The other tests follow connectivity by abut's own port names, so they would
not notice a feedthrough whose `assign` is wrong. These compare behavior.
"""

import shutil
import subprocess
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from textwrap import dedent

import pytest

from conftest import EMPTY, EXAMPLES, route_to, routes

pytestmark = pytest.mark.skipif(
    shutil.which("verilator") is None, reason="Verilator is not installed"
)

CYCLES = 300  # enough for an 8-bit counter to take every value

COUNTER = """
module counter #(parameter int W = 1) (input logic clk, output logic [W-1:0] o);
    always_ff @(posedge clk) o <= o + 1'b1;
endmodule
"""
REGISTER = """
module register #(parameter int W = 1) (
    input  logic         clk,
    input  logic [W-1:0] i,
    output logic [W-1:0] q
);
    always_ff @(posedge clk) q <= i;
endmodule
"""


def run(*args) -> str:
    result = subprocess.run([str(a) for a in args],
                            capture_output=True, text=True, timeout=120, check=False)
    assert result.returncode == 0, f"{args[0]} failed:\n{result.stdout}{result.stderr}"
    return result.stdout


def lint(sources: list[Path], *flags: str) -> None:
    run("verilator", "--lint-only", "-Wall", *flags, "--top-module", "top", *sources)


def simulate(sources: list[Path], outputs: dict[str, int], work: Path,
             inputs: dict[str, int] | None = None) -> list[str]:
    """Clock `top` and return its outputs (name -> width), one line per cycle.

    Its inputs start at zero and change every cycle.
    """
    work.mkdir()
    inputs = inputs or {}
    decls = "\n".join(f"    logic [{w - 1}:0] {name};" for name, w in outputs.items())
    decls += "".join(f"\n    logic [{w - 1}:0] {name} = 0;" for name, w in inputs.items())
    steps = " ".join(f"{name} = {name} + {w}'({37 + 2 * i});"
                     for i, (name, w) in enumerate(inputs.items()))
    tb = work / "tb.sv"
    tb.write_text(f"""
module tb;
    logic clk = 0;
{decls}
    top dut (.*);
    initial begin
        repeat ({CYCLES}) begin
            #5 clk = 1;
            #5 $display("OUT{' %h' * len(outputs)}", {", ".join(outputs)});
            clk = 0; {steps}
        end
        $finish;
    end
endmodule
""")
    run("verilator", "--binary", "--timing", "-CFLAGS", "-O0", "--top-module", "tb",
        "--Mdir", work / "obj", tb, *sources)
    # The registers have no reset; start them all at zero.
    stdout = run(work / "obj" / "Vtb", "+verilator+rand+reset+0")
    lines = [line for line in stdout.splitlines() if line.startswith("OUT")]
    assert len(lines) == CYCLES
    return lines


def simulate_both(before, after, outputs, tmp_path, inputs=None) -> tuple[list[str], list[str]]:
    """Simulate two versions of a design side by side; building them takes most of the time."""
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(simulate, before, outputs, tmp_path / "sim_before", inputs)
        second = pool.submit(simulate, after, outputs, tmp_path / "sim_after", inputs)
        return first.result(), second.result()


def assert_same_behavior(sources, spec, outputs, feedthroughs, tmp_path) -> None:
    """Route the design, check it lints cleanly, and compare it with the input."""
    plan, routed, _ = route_to(sources, spec, tmp_path / "routed")
    assert [ft.instance for ft in plan.feedthroughs] == feedthroughs
    lint(routed)
    before, after = simulate_both(sources, routed, outputs, tmp_path)
    assert len(set(before)) > 1, "the outputs never change, so the comparison shows nothing"
    assert after == before


GRID = EXAMPLES / "grid2x2"
GRID_SOURCES = sorted((GRID / "rtl").glob("*.sv"))
GRID_ROUTES = tomllib.loads((GRID / "routes.toml").read_text())
GRID_OUTPUTS = {"flag_q": 1, "data_q": 8, "count": 4}


def test_tile_row(tmp_path):
    """Every way of sharing layouts leaves the behavior of the row unchanged."""
    sources = sorted((EXAMPLES / "tile_row" / "rtl").glob("*.sv"))
    reuse = tomllib.loads((EXAMPLES / "tile_row" / "routes.toml").read_text())
    entries = [{"net": r["net"], "via": r["via"]} for r in reuse["route"]]
    groups = [{"name": "tile", "instances": ["u_t0", "u_t1"]},
              {"name": "tile_right", "instances": ["u_t2", "u_t3"]}]
    # Each net uses a different feedthrough in every tile it crosses.
    def turn(r, i):
        return f"f{(int(r['feedthrough'][-1]) + int(i[-1])) % 3}"

    turning = [{"net": r["net"],
                "via": [{"instance": i, "feedthrough": turn(r, i)} for i in r["via"]]}
               for r in reuse["route"]]
    variants = {
        "reuse": reuse,
        "turning": routes(*turning, modules=({"name": "tile", "layout": "shared"},)),
        "shared": routes(*entries, modules=({"name": "tile", "layout": "shared"},)),
        "unique": routes(*entries, modules=({"name": "tile", "layout": "unique"},)),
        "groups": routes(*entries, modules=({"name": "tile", "groups": groups},)),
    }
    designs = {"before": sources}
    for name, spec in variants.items():
        designs[name] = route_to(sources, spec, tmp_path / name)[1]
        # Open outputs of unused feedthroughs, and copies in the original's file, are intended.
        lint(designs[name], "-Wno-PINCONNECTEMPTY", "-Wno-DECLFILENAME")
    outputs = {f"out{i}": 8 for i in range(4)}
    with ThreadPoolExecutor() as pool:
        runs = {name: pool.submit(simulate, files, outputs, tmp_path / f"sim_{name}")
                for name, files in designs.items()}
        results = {name: future.result() for name, future in runs.items()}
    # Each output has its own values, so swapped connections would show.
    columns = list(zip(*(line.split()[1:] for line in results["before"]), strict=True))
    assert len(set(columns)) == 4 and all(len(set(c)) > 1 for c in columns)
    for name in variants:
        assert results[name] == results["before"], name


DELAY = """
module delay #(parameter int W = 8, parameter int N = 1) (
    input  logic         clk,
    input  logic [W-1:0] i,
    output logic [W-1:0] o
);
    logic [W-1:0] r [N];
    always_ff @(posedge clk) begin
        r[0] <= i;
        for (int k = 1; k < N; k++) r[k] <= r[k-1];
    end
    assign o = r[N-1];
endmodule
"""


def compare_registered(before, routed, expected, outputs, tmp_path) -> None:
    """The routed design must match `expected`, cycle by cycle, and differ from the original."""
    designs = {"before": before, "routed": routed, "expected": expected}
    with ThreadPoolExecutor() as pool:
        runs = {name: pool.submit(simulate, files, outputs, tmp_path / f"sim_{name}")
                for name, files in designs.items()}
        results = {name: future.result() for name, future in runs.items()}
    assert results["routed"] == results["expected"]
    assert results["routed"] != results["before"]


def test_registers_in_a_chain(write_sv, tmp_path):
    #   u_s -> u_f1 (1 register) -> u_t1
    #                            -> u_f2 (3 registers) -> u_t2
    def top(blocks: str, n1: str, n2: str) -> str:
        return dedent(f"""
        module top (input logic clk, output logic [7:0] q1, output logic [7:0] q2);
            logic [7:0] n;
            counter  #(8) u_s  (.clk(clk), .o(n));
            {blocks}
            register #(8) u_t1 (.clk(clk), .i({n1}), .q(q1));
            register #(8) u_t2 (.clk(clk), .i({n2}), .q(q2));
        endmodule
        """)

    # The blocks need a use for their clock, or lint reports it in the original.
    block = "module {0} (input logic ck, output logic t);\n    assign t = ck;\nendmodule\n"
    uses = "logic t1, t2; block1 u_f1 (.ck(clk), .t(t1)); block2 u_f2 (.ck(clk), .t(t2));"
    sources = write_sv(top=top(uses, "n", "n"), counter=COUNTER, register=REGISTER,
                       block1=block.format("block1"), block2=block.format("block2"))
    delays = """logic [7:0] n1, n2;
            delay #(.N(1)) d1 (.clk(clk), .i(n), .o(n1));
            delay #(.N(4)) d2 (.clk(clk), .i(n), .o(n2));"""
    reference = tmp_path / "reference.sv"
    reference.write_text(top(delays, "n1", "n2") + COUNTER + REGISTER + DELAY)

    f1 = {"instance": "u_f1", "registers": 1}
    spec = routes({"net": "n", "to": ["u_t1"], "via": [f1]},
                  {"net": "n", "to": ["u_t2"], "via": [f1, {"instance": "u_f2", "registers": 3}]},
                  modules=({"name": "block1", "clock": "ck"}, {"name": "block2", "clock": "ck"}))
    plan, routed, _ = route_to(sources, spec, tmp_path / "routed")
    assert plan.routes[0].latency == {"u_t1": 1, "u_t2": 4}
    lint(routed, "-Wno-UNUSEDSIGNAL")  # t1 and t2
    compare_registered(sources, routed, [reference], {"q1": 8, "q2": 8}, tmp_path)


def test_registers_in_a_shared_layout(tmp_path):
    """The tile row, with one cycle for each tile that a net crosses."""
    sources = sorted((EXAMPLES / "tile_row" / "rtl").glob("*.sv"))
    spec = tomllib.loads((EXAMPLES / "tile_row" / "routes.toml").read_text())
    spec["module"][0]["clock"] = "clk"
    for entry in spec["route"]:
        entry["registers"] = 1
    _, routed, _ = route_to(sources, spec, tmp_path / "routed")
    lint(routed)

    top = next(p for p in sources if p.name == "top.sv")
    text, delays = top.read_text(), ""
    for entry in spec["route"]:
        net = entry["net"]
        delays += (f"    logic [7:0] {net}_d;\n    delay #(.N({len(entry['via'])})) d_{net} "
                   f"(.clk(clk), .i({net}), .o({net}_d));\n")
        # The sink's connection is the last one: drivers are written first.
        head, tail = text.rsplit(f"({net})", 1)
        text = f"{head}({net}_d){tail}"
    reference = tmp_path / "top.sv"
    reference.write_text(text.replace("    ctrl u_ctrl", delays + "\n    ctrl u_ctrl") + DELAY)
    expected = [reference, *(p for p in sources if p != top)]
    compare_registered(sources, routed, expected, {f"out{i}": 8 for i in range(4)}, tmp_path)


# New nets have the type of the original, so the bits that are not on a route are unused.
# This filter is the one that the documentation recommends.
LINT_FILTER = """
`verilator_config
lint_off -rule UNUSEDSIGNAL -file "*" -match "*__ft_*"
"""
PARTS_TOP = """
// verilator lint_off ASCRANGE
module top (
    input  logic        clk,
    output logic [7:0]  q_low, q_field,
    output logic [15:0] q_wide, q_mixed, q_signed
);
    logic [15:0]       bus;
    p::req_t           req;
    logic signed [7:0] s;
    logic [0:7]        up;
    logic [7:0]        mem [2];
    // Every counter has its own step, so that no two nets are alike.
    counter #(8, 1)  u_s1 (.clk(clk), .o(bus[7:0]));
    counter #(8, 3)  u_s2 (.clk(clk), .o(bus[15:8]));
    counter #(8, 5)  u_s3 (.clk(clk), .o(req));
    counter #(8, 7)  u_s4 (.clk(clk), .o(s));
    counter #(8, 9)  u_s5 (.clk(clk), .o(up));
    counter #(8, 11) u_s6 (.clk(clk), .o(mem[0]));
    counter #(8, 13) u_s7 (.clk(clk), .o(mem[1]));
    empty u_f ();
    empty2 u_g ();
    register #(8)  u_low    (.clk(clk), .i({bus[3:0], up[0:3]}), .q(q_low));
    register #(8)  u_field  (.clk(clk), .i({req.data, req.valid, up[4:7]}), .q(q_field));
    register #(16) u_wide   (.clk(clk), .i({bus[7:0], mem[1]}), .q(q_wide));
    register #(16) u_mixed  (.clk(clk), .i({mem[0], bus[8+:4], bus[15:12]}), .q(q_mixed));
    register #(16) u_signed (.clk(clk), .i(16'(s)), .q(q_signed));
endmodule
"""
PARTS_TYPE = """
package p;
    typedef struct packed {logic valid; logic [2:0] data; logic [3:0] spare;} req_t;
endpackage
"""
STEP_COUNTER = """
module counter #(parameter int W = 1, parameter int STEP = 1) (
    input  logic         clk,
    output logic [W-1:0] o
);
    always_ff @(posedge clk) o <= o + W'(STEP);
endmodule
"""
PARTS_OUTPUTS = {"q_low": 8, "q_field": 8, "q_wide": 16, "q_mixed": 16, "q_signed": 16}


def parts_sources(write_sv) -> list[Path]:
    return write_sv(a_type=PARTS_TYPE, top=PARTS_TOP, counter=STEP_COUNTER, register=REGISTER,
                    empty=EMPTY, empty2=EMPTY.replace("empty", "empty2"))


def test_parts_of_nets(write_sv, tmp_path):
    sources = parts_sources(write_sv)
    allowed = "-Wno-UNUSEDSIGNAL", "-Wno-DECLFILENAME"  # already in the original
    lint(sources, *allowed)
    spec = routes(
        {"net": "bus[7:0]", "via": ["u_f", "u_g"]},
        {"net": "bus[15:8]", "via": ["u_f"]},
        {"net": "req", "via": ["u_f"]},
        {"net": "s", "via": ["u_g"]},
        {"net": "up", "via": ["u_f"], "to": ["u_low"]},
        {"net": "up", "via": ["u_f", "u_g"], "to": ["u_field"]},
        {"net": "mem[1]", "via": ["u_g", "u_f"]},
    )
    plan, routed, _ = route_to(sources, spec, tmp_path / "routed")
    assert len(plan.feedthroughs) == 9
    lint(routed, *allowed)
    before, after = simulate_both(sources, routed, PARTS_OUTPUTS, tmp_path)
    assert len(set(before)) > 100
    assert after == before


def test_lint_filter_keeps_real_mistakes(write_sv, tmp_path):
    top = """
module top (input logic clk, output logic [7:0] q);
    logic [15:0] n;
    counter #(16) u_s (.clk(clk), .o(n));
    empty u_f ();
    register #(8) u_t (.clk(clk), .i(n[7:0]), .q(q));
endmodule
"""
    sources = write_sv(top=top, counter=COUNTER, register=REGISTER, empty=EMPTY)
    spec = routes({"net": "n[7:0]", "via": ["u_f"]})
    _, routed, _ = route_to(sources, spec, tmp_path / "routed")
    config = tmp_path / "filter.vlt"
    config.write_text(LINT_FILTER + 'lint_off -rule UNUSEDSIGNAL -file "*" -match "*\'n\'*"\n')
    lint([config, *routed])
    file = next(p for p in routed if p.name == "top.sv")
    file.write_text(file.read_text().replace(".i(n__ft_u_f[7:0])", ".i(n__ft_u_f[8:1])"))
    with pytest.raises(AssertionError, match="UNDRIVEN"):
        lint([config, *routed])


def test_registers_on_a_part(write_sv, tmp_path):
    """Two cycles for the upper half of the bus, and none for the rest."""
    sources = parts_sources(write_sv)
    block = tmp_path / "src" / "empty.sv"
    block.write_text("module empty (input logic ck, output logic t);\n"
                     "    assign t = ck;\nendmodule\n")
    top = tmp_path / "src" / "top.sv"
    text = top.read_text().replace("empty u_f ();", "logic t;\n    empty u_f (.ck(clk), .t(t));")
    top.write_text(text)
    spec = routes({"net": "bus[15:8]", "via": ["u_f"], "registers": 2},
                  {"net": "bus[7:0]", "via": ["u_f"]},
                  modules=({"name": "empty", "clock": "ck"},))
    plan, routed, _ = route_to(sources, spec, tmp_path / "routed")
    assert plan.warnings == []  # no block reads both halves

    reference = tmp_path / "reference.sv"
    delayed = text.replace("bus[8+:4], bus[15:12]", "high[3:0], high[7:4]")
    assert delayed != text
    delayed = delayed.replace("logic t;", "logic t;\n    logic [7:0] high;\n"
                              "    delay #(.N(2)) d (.clk(clk), .i(bus[15:8]), .o(high));")
    reference.write_text(delayed + DELAY)
    expected = [p if p != top else reference for p in sources]
    compare_registered(sources, routed, expected, PARTS_OUTPUTS, tmp_path)


@pytest.mark.parametrize("via", ["u_b", "u_c"])
def test_grid2x2(via, tmp_path):
    spec = routes({"net": "a_to_d", "via": [via]})
    assert_same_behavior(GRID_SOURCES, spec, GRID_OUTPUTS, [via], tmp_path)


def test_comparison_detects_a_wrong_feedthrough(tmp_path):
    _, routed, _ = route_to(GRID_SOURCES, GRID_ROUTES, tmp_path / "routed")
    b = next(p for p in routed if p.name == "b.sv")
    good = "assign ft_a_to_d_out = ft_a_to_d_in;"
    assert good in b.read_text()
    b.write_text(b.read_text().replace(good, "assign ft_a_to_d_out = ft_a_to_d_in ^ 8'h80;"))
    before, after = simulate_both(GRID_SOURCES, routed, GRID_OUTPUTS, tmp_path)
    assert after != before


def test_chain_of_feedthroughs(write_sv, tmp_path):
    #   u_s -> u_f1 -> u_f2 -> u_t
    top = """
    module top (input logic clk, output logic [7:0] q);
        logic [7:0] n;
        counter  #(8) u_s  (.clk(clk), .o(n));
        empty         u_f1 ();
        empty2        u_f2 ();
        register #(8) u_t  (.clk(clk), .i(n), .q(q));
    endmodule
    """
    empty2 = EMPTY.replace("module empty", "module empty2")
    sources = write_sv(top=dedent(top), counter=COUNTER, register=REGISTER,
                       empty=EMPTY, empty2=empty2)
    spec = routes({"net": "n", "via": ["u_f1", "u_f2"]})
    assert_same_behavior(sources, spec, {"q": 8}, ["u_f1", "u_f2"], tmp_path)


def test_shared_feedthrough_for_two_sinks(write_sv, tmp_path):
    #   u_s -> u_f -> u_t1
    #              -> u_t2
    top = """
    module top (input logic clk, output logic [7:0] q1, output logic [7:0] q2);
        logic [7:0] n;
        counter  #(8) u_s  (.clk(clk), .o(n));
        empty         u_f  ();
        register #(8) u_t1 (.clk(clk), .i(n), .q(q1));
        register #(8) u_t2 (.clk(clk), .i(n), .q(q2));
    endmodule
    """
    sources = write_sv(top=dedent(top), counter=COUNTER, register=REGISTER, empty=EMPTY)
    spec = routes({"net": "n", "via": ["u_f"]})
    assert_same_behavior(sources, spec, {"q1": 8, "q2": 8}, ["u_f"], tmp_path)


@pytest.mark.parametrize("connections", [".clk, .i, .q", ".*"])
def test_implicit_connections(connections, write_sv, tmp_path):
    top = f"""
    module top (input logic clk, output logic [7:0] q);
        logic [7:0] i;
        counter  #(8) u_s (.clk, .o(i));
        empty         u_f ();
        register #(8) u_t ({connections});
    endmodule
    """
    sources = write_sv(top=dedent(top), counter=COUNTER, register=REGISTER, empty=EMPTY)
    spec = routes({"net": "i", "via": ["u_f"]})
    assert_same_behavior(sources, spec, {"q": 8}, ["u_f"], tmp_path)


PORTS_TOP = """
module top (
    input  logic       clk,
    input  logic [7:0] cfg_i,
    output logic [7:0] stat_o,
    output logic [7:0] seen_o,
    output logic       e_o
);
    register #(1) u_e  (.clk(clk), .i(cfg_i[0]), .q(e_o));
    side          u_s  (.ck(clk));
    register #(8) u_in (.clk(clk), .i(cfg_i), .q(stat_o));
    register #(8) u_m  (.clk(clk), .i(stat_o), .q(seen_o));
endmodule
"""
SIDE = """
module side (input logic ck);
    logic unused;
    assign unused = ck;
endmodule
"""
PORTS_INPUTS, PORTS_OUTPUTS = {"cfg_i": 8}, {"stat_o": 8, "seen_o": 8, "e_o": 1}


def test_top_level_ports(write_sv, tmp_path):
    sources = write_sv(top=PORTS_TOP, register=REGISTER, side=SIDE)
    spec = routes({"net": "cfg_i", "via": ["u_s"], "to": ["u_in"]},
                  {"net": "stat_o", "via": ["u_s"], "to": ["stat_o"]})
    _, routed, _ = route_to(sources, spec, tmp_path / "routed")
    lint(routed, "-Wno-UNUSEDSIGNAL")
    before, after = simulate_both(sources, routed, PORTS_OUTPUTS, tmp_path, PORTS_INPUTS)
    assert len(set(before)) > 100
    assert after == before


def test_registers_at_top_level_ports(write_sv, tmp_path):
    """One cycle on the way in and two on the way out; only the port gets the second part."""
    sources = write_sv(top=PORTS_TOP, register=REGISTER, side=SIDE)
    spec = routes({"net": "cfg_i", "via": ["u_s"], "to": ["u_in"], "registers": 1},
                  {"net": "stat_o", "via": ["u_s"], "to": ["stat_o"], "registers": 2},
                  modules=({"name": "side", "clock": "ck"},))
    _, routed, _ = route_to(sources, spec, tmp_path / "routed")
    lint(routed, "-Wno-UNUSEDSIGNAL")
    before, after = simulate_both(sources, routed, PORTS_OUTPUTS, tmp_path, PORTS_INPUTS)
    delay = {"stat_o": 3, "seen_o": 1, "e_o": 0}
    for i, name in enumerate(PORTS_OUTPUTS, start=1):
        first, second = ([line.split()[i] for line in lines] for lines in (before, after))
        assert len(set(first)) > 1
        assert second[delay[name]:] == first[:CYCLES - delay[name]], name


BROADCAST_TOP = """
module top (
    input  logic       clk,
    input  logic       en_i,
    input  logic [7:0] cfg_i,
    output logic [7:0] q0,
    output logic [7:0] q1,
    output logic [7:0] q2
);
    tile u_t0 (.clk(clk), .en(en_i), .cfg(cfg_i), .q(q0));
    tile u_t1 (.clk(clk), .en(en_i), .cfg(cfg_i), .q(q1));
    tile u_t2 (.clk(clk), .en(en_i), .cfg(cfg_i), .q(q2));
endmodule
"""
BROADCAST_TILE = """
module tile (input logic clk, input logic en, input logic [7:0] cfg, output logic [7:0] q);
    always_ff @(posedge clk) if (en) q <= cfg;
endmodule
"""


@pytest.mark.parametrize("registers", [0, 1])
def test_passing_on_a_net_that_is_read(write_sv, tmp_path, registers):
    """A row of tiles that all read the same nets; each register delays the tiles beyond it."""
    sources = write_sv(top=BROADCAST_TOP, tile=BROADCAST_TILE)
    spec = routes(*({"net": net, "via": ["u_t0", "u_t1"], "registers": registers}
                    for net in ("en_i", "cfg_i")),
                  modules=({"name": "tile", "layout": "shared", "clock": "clk"},),
                  aligned=(["en_i", "cfg_i"],))
    _, routed, _ = route_to(sources, spec, tmp_path / "routed")
    lint(routed, "-Wno-PINCONNECTEMPTY")
    before, after = simulate_both(sources, routed, {"q0": 8, "q1": 8, "q2": 8}, tmp_path,
                                  {"en_i": 1, "cfg_i": 8})
    for tile in range(3):
        first, second = ([line.split()[tile + 1] for line in x] for x in (before, after))
        delay = tile * registers
        assert len(set(first)) > 50
        assert second[delay:] == first[:CYCLES - delay], tile


NESTED_TOP = """
module cluster (
    input  logic        clk,
    input  logic [7:0]  cfg_i,
    input  logic [15:0] pair,
    output logic [7:0]  y,
    output logic [7:0]  z
);
    logic [7:0] q;
    counter  #(.W(8)) u_l (.clk(clk), .o(q));
    mix               u_r (.clk(clk), .a(cfg_i), .b(q), .y(y));
    mix2              u_s (.clk(clk), .a(pair[15:8]), .b(pair[7:0]), .y(z));
endmodule

module top (input logic clk, output logic [7:0] y0, output logic [7:0] y1, output logic [7:0] y2);
    logic [7:0] data, cfg, inner;
    count3   u_a  (.clk(clk), .o(data));
    count5   u_c  (.clk(clk), .o(cfg));
    cluster  u_cl (.clk(clk), .cfg_i(cfg), .pair({cfg, data}), .y(inner), .z(y2));
    register #(.W(8)) u_d (.clk(clk), .i(data), .q(y1));
    register2         u_e (.clk(clk), .i(inner), .q(y0));
endmodule
"""


def nested_sources(write_sv):
    cluster, top = NESTED_TOP.split("endmodule\n", 1)

    def mix(name):
        return f"""
module {name} (input logic clk, input logic [7:0] a, input logic [7:0] b, output logic [7:0] y);
    always_ff @(posedge clk) y <= (a ^ (b << 1)) + 8'd1;
endmodule
"""

    def count(n):
        return f"""
module count{n} (input logic clk, output logic [7:0] o);
    always_ff @(posedge clk) o <= o + 8'd{n};
endmodule
"""
    register2 = REGISTER.replace("module register", "module register2").replace("W = 1", "W = 8")
    return write_sv(top=top, cluster=cluster + "endmodule\n", counter=COUNTER,
                    register=REGISTER, register2=register2, mix=mix("mix"), mix2=mix("mix2"),
                    count3=count(3), count5=count(5))


def test_nested_blocks(write_sv, tmp_path):
    """Through a wrapper, into it, out of it, and to a part of one of its ports."""
    spec = routes({"net": "data", "via": ["u_cl.u_l", "u_cl.u_r"], "to": ["u_d"]},
                  {"net": "cfg", "via": ["u_d"], "to": ["u_cl"]},
                  {"net": "inner", "via": ["u_cl.u_l", "u_cl.u_s", "u_d"]},
                  {"net": "u_cl.q", "via": ["u_cl.u_s"]})
    sources = nested_sources(write_sv)
    plan, routed, _ = route_to(sources, spec, tmp_path / "routed")
    assert sum(not ft.inside for ft in plan.feedthroughs) == 7
    lint(routed, "-Wno-UNUSEDSIGNAL")  # only half of `pair` goes through u_l
    before, after = simulate_both(sources, routed, {"y0": 8, "y1": 8, "y2": 8}, tmp_path)
    assert len(set(before)) > 50
    assert after == before


def test_registers_in_nested_blocks(write_sv, tmp_path):
    sources = nested_sources(write_sv)
    spec = routes({"net": "data", "via": ["u_cl.u_l", "u_cl.u_r"], "to": ["u_d"],
                   "registers": 1},
                  modules=({"name": "counter", "clock": "clk"}, {"name": "mix", "clock": "clk"}))
    plan, routed, _ = route_to(sources, spec, tmp_path / "routed")
    assert plan.routes[0].latency == {"u_d": 2}
    lint(routed, "-Wno-UNUSEDSIGNAL")  # it continues only half of `pair`
    before, after = simulate_both(sources, routed, {"y0": 8, "y1": 8, "y2": 8}, tmp_path)
    y0, y1, y2 = ([line.split()[i] for line in before] for i in (1, 2, 3))
    r0, r1, r2 = ([line.split()[i] for line in after] for i in (1, 2, 3))
    assert (r0, r2) == (y0, y2)
    assert len(set(y1)) > 50 and r1[2:] == y1[:-2]


ASSIGNS = """
module top (input logic clk, input logic [7:0] x, output logic [7:0] y, output logic [7:0] z);
    logic [7:0]  a_data, d_data, c_y;
    logic [15:0] c_in;
    assign c_in[7:0]  = a_data;
    assign {c_in[11:8], c_in[15:12]} = {d_data[7:4], 2'b10, d_data[1:0]};
    assign y = c_y;
    assign z = x;

    counter  #(.W(8))  u_a (.clk(clk), .o(a_data));
    register #(.W(1))  u_b (.clk(clk), .i(1'b0), .q());
    mix                u_c (.clk(clk), .in(c_in), .y(c_y));
    count3             u_d (.clk(clk), .o(d_data));
endmodule
"""


@pytest.mark.parametrize("registers", [0, 1])
def test_nets_joined_by_assigns(write_sv, tmp_path, registers):
    mix = """
module mix (input logic clk, input logic [15:0] in, output logic [7:0] y);
    always_ff @(posedge clk) y <= (in[7:0] ^ (in[15:8] << 1)) + 8'd1;
endmodule
"""
    count3 = COUNTER.replace("counter #(parameter int W = 1)", "count3").replace(
        "W-1", "7").replace("1'b1", "8'd3")
    sources = write_sv(top=ASSIGNS, counter=COUNTER, register=REGISTER, mix=mix, count3=count3)
    spec = routes({"net": "a_data", "via": ["u_b"]},
                  {"net": "d_data", "via": ["u_b", "u_a"]},
                  {"net": "c_y", "via": ["u_d"], "to": ["y"], "registers": registers},
                  {"net": "x", "via": ["u_a", "u_c"], "to": ["z"], "registers": registers},
                  modules=tuple({"name": m, "clock": "clk"} for m in ("counter", "count3", "mix")))
    plan, routed, _ = route_to(sources, spec, tmp_path / "routed")
    assert len(plan.feedthroughs) == 6
    lint(routed, "-Wno-PINCONNECTEMPTY", "-Wno-UNUSEDSIGNAL")  # c_in has constants
    before, after = simulate_both(sources, routed, {"y": 8, "z": 8}, tmp_path, {"x": 8})
    # The input changes between clock edges, so its first register adds no cycle here.
    for i, delay in ((1, registers), (2, registers)):
        was, now = ([line.split()[i] for line in lines] for lines in (before, after))
        assert len(set(was)) > 50
        assert now[delay + 1:] == was[1:len(was) - delay]


ENUMS = """
package p;
    typedef enum logic [1:0] {IDLE, LOAD, RUN, DONE} state_t;
    typedef struct packed {state_t state; logic [1:0] count;} req_t;
endpackage
module fsm #(parameter p::state_t FIRST = p::IDLE) (input logic clk, output p::state_t o);
    p::state_t state = FIRST;
    assign o = state;
    always_ff @(posedge clk)
        case (state)
            p::IDLE: state <= p::LOAD;
            p::LOAD: state <= p::RUN;
            p::RUN:  state <= p::DONE;
            default: state <= p::IDLE;
        endcase
endmodule
module check (input logic clk, input p::state_t i, output logic [1:0] q);
    always_ff @(posedge clk) q <= i == p::RUN ? 2'd3 : i;
endmodule
module cluster (input logic clk, input p::state_t n, output logic [1:0] q);
    empty u_f ();
    check u_i (.clk(clk), .i(n), .q(q));
endmodule
module top (input logic clk, output logic [1:0] q0, output logic [1:0] q1, output logic [1:0] q2,
            output logic [1:0] q3, output p::state_t s_o);
    p::state_t n;
    p::req_t   req;
    counter #(2)       u_c  (.clk(clk), .o(req.count));
    fsm                u_s  (.clk(clk), .o(n));
    fsm #(p::LOAD)     u_s2 (.clk(clk), .o(req.state));
    fsm #(p::DONE)     u_s3 (.clk(clk), .o(s_o));
    empty2             u_g  ();
    cluster            u_cl (.clk(clk), .n(n), .q(q0));
    check              u_t  (.clk(clk), .i(n), .q(q1));
    check              u_t2 (.clk(clk), .i(req.state), .q(q2));
    register #(2)      u_t3 (.clk(clk), .i(req.count), .q(q3));
endmodule
"""


def test_enums(write_sv, tmp_path):
    """Through a wrapper with a reader in it, as a field, and to an output port."""
    sources = write_sv(top=ENUMS, counter=COUNTER, register=REGISTER, empty=EMPTY,
                       empty2=EMPTY.replace("empty", "empty2"))
    spec = routes({"net": "n", "via": ["u_g", "u_cl.u_f"], "to": ["u_cl.u_i", "u_t"]},
                  {"net": "req.state", "via": ["u_g"]},
                  {"net": "s_o", "via": ["u_g"], "to": ["s_o"]})
    plan, routed, _ = route_to(sources, spec, tmp_path / "routed")
    assert sum(not ft.inside for ft in plan.feedthroughs) == 4
    # Several modules in one file, and only a field of the new `req` net is used.
    lint(routed, "-Wno-DECLFILENAME", "-Wno-UNUSEDSIGNAL", "-Wno-UNDRIVEN")
    outputs = {"q0": 2, "q1": 2, "q2": 2, "q3": 2, "s_o": 2}
    before, after = simulate_both(sources, routed, outputs, tmp_path)
    assert all(len({line.split()[i] for line in before}) > 2 for i in range(1, 6))
    assert after == before


WRAPPER_FIELDS = """
package p;
    typedef struct packed {logic [3:0] state; logic [3:0] data;} req_t;
endpackage
module cluster (input logic clk, input p::req_t req_i, output logic [3:0] q0,
                output logic [3:0] q1);
    side          u_l (.ck(clk));
    side2         u_m (.ck(clk));
    register #(4) u_f (.clk(clk), .i(req_i.state), .q(q0));
    register #(4) u_b (.clk(clk), .i(req_i.data), .q(q1));
endmodule
module top (input logic clk, output logic [3:0] q0, output logic [3:0] q1, output logic [3:0] q2);
    p::req_t req;
    counter  #(8) u_s  (.clk(clk), .o(req));
    cluster       u_cl (.clk(clk), .req_i(req), .q0(q0), .q1(q1));
    register #(4) u_t  (.clk(clk), .i(req.data), .q(q2));
endmodule
"""


@pytest.mark.parametrize("registers", [0, 1])
def test_fields_in_a_wrapper(write_sv, tmp_path, registers):
    """Only `data` gets registers. It goes to a block in the wrapper and to one outside it."""
    sources = write_sv(top=WRAPPER_FIELDS, counter=COUNTER, register=REGISTER, side=SIDE,
                       side2=SIDE.replace("side", "side2"))
    spec = routes({"net": "req.state", "via": ["u_cl.u_l"], "to": ["u_cl.u_f"]},
                  {"net": "req.data", "via": ["u_cl.u_l"], "to": ["u_cl.u_b"],
                   "registers": registers},
                  {"net": "req.data", "via": ["u_cl.u_l", "u_cl.u_m"], "to": ["u_t"],
                   "registers": registers},
                  modules=({"name": "side", "clock": "ck"}, {"name": "side2", "clock": "ck"}))
    _, routed, _ = route_to(sources, spec, tmp_path / "routed")
    lint(routed, "-Wno-DECLFILENAME", "-Wno-UNUSEDSIGNAL", "-Wno-UNDRIVEN")
    before, after = simulate_both(sources, routed, {"q0": 4, "q1": 4, "q2": 4}, tmp_path)
    for i, delay in ((1, 0), (2, registers), (3, 2 * registers)):
        was, now = ([line.split()[i] for line in lines] for lines in (before, after))
        assert len(set(was)) > 5
        assert now[delay:] == was[:len(was) - delay]


SPLIT = """
package p;
    typedef struct packed {logic [2:0] kind; logic [4:0] data;} req_t;
endpackage
module cluster (input logic clk, input p::req_t req_i, output logic [7:0] q);
    side          u_l (.ck(clk));
    register #(8) u_i (.clk(clk), .i(req_i), .q(q));
endmodule
module top (input logic clk, output logic [15:0] q0, output logic [7:0] q1, output logic [15:0] q2);
    logic [3:0][3:0] all;
    logic [15:0]     copy;
    p::req_t         req;
    assign copy = {all[1:0], all[3:2]};
    counter #(4, 1) u_s0 (.clk(clk), .o(all[0]));
    counter #(4, 3) u_s1 (.clk(clk), .o(all[1]));
    counter #(4, 5) u_s2 (.clk(clk), .o(all[2]));
    counter #(4, 7) u_s3 (.clk(clk), .o(all[3]));
    counter #(3, 1) u_k  (.clk(clk), .o(req.kind));
    counter #(5, 3) u_d  (.clk(clk), .o(req.data));
    side2           u_f  (.ck(clk));
    cluster         u_cl (.clk(clk), .req_i(req), .q(q1));
    register #(16)  u_h  (.clk(clk), .i(all), .q(q0));
    register #(16)  u_c  (.clk(clk), .i(copy), .q(q2));
endmodule
"""


@pytest.mark.parametrize("registers", [0, 1])
def test_split_connections(write_sv, tmp_path, registers):
    """An array, an `assign`, and a struct that enters a wrapper, each with only some routes."""
    step = COUNTER.replace("int W = 1", "int W = 1, parameter int S = 1").replace("1'b1", "W'(S)")
    sources = write_sv(top=SPLIT, counter=step, register=REGISTER, side=SIDE,
                       side2=SIDE.replace("side", "side2"))
    spec = routes({"net": "all[1]", "via": ["u_f"], "registers": registers},
                  {"net": "all[3]", "via": ["u_f", "u_cl"], "to": ["u_h"]},
                  {"net": "req.kind", "via": ["u_f", "u_cl.u_l"]},
                  modules=({"name": "side2", "clock": "ck"},))
    plan, routed, _ = route_to(sources, spec, tmp_path / "routed")
    assert len(plan.splits) == 4
    lint(routed, "-Wno-DECLFILENAME", "-Wno-UNUSEDSIGNAL", "-Wno-UNDRIVEN")
    before, after = simulate_both(sources, routed, {"q0": 16, "q1": 8, "q2": 16}, tmp_path)
    # Where the bits of `all[1]` are in each output. Only those can be late.
    for i, late in ((1, 0xF0), (2, 0), (3, 0xF000)):
        was, now = ([int(line.split()[i], 16) for line in lines] for lines in (before, after))
        assert len(set(was)) > 10
        assert [x & ~late for x in now] == [x & ~late for x in was]
        assert [x & late for x in now[registers:]] == [x & late for x in was[:len(was) - registers]]
