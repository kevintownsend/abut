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
    result = subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, f"{args[0]} failed:\n{result.stdout}{result.stderr}"
    return result.stdout


def lint(sources: list[Path], *flags: str) -> None:
    run("verilator", "--lint-only", "-Wall", *flags, "--top-module", "top", *sources)


def simulate(sources: list[Path], outputs: dict[str, int], work: Path) -> list[str]:
    """Clock `top` and return its outputs (name -> width), one line per cycle."""
    work.mkdir()
    decls = "\n".join(f"    logic [{w - 1}:0] {name};" for name, w in outputs.items())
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
            clk = 0;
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


def simulate_both(before, after, outputs, tmp_path) -> tuple[list[str], list[str]]:
    """Simulate two versions of a design side by side; building them takes most of the time."""
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(simulate, before, outputs, tmp_path / "sim_before")
        second = pool.submit(simulate, after, outputs, tmp_path / "sim_after")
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
    turning = [{"net": r["net"],
                "via": [{"instance": i, "feedthrough": f"f{(int(r['feedthrough'][-1]) + int(i[-1])) % 3}"}
                        for i in r["via"]]} for r in reuse["route"]]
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
    columns = list(zip(*(line.split()[1:] for line in results["before"])))
    assert len(set(columns)) == 4 and all(len(set(c)) > 1 for c in columns)
    for name in variants:
        assert results[name] == results["before"], name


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
    sources = write_sv(top=dedent(top), counter=COUNTER, register=REGISTER, empty=EMPTY, empty2=empty2)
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
