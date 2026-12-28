"""abut skips the logic inside blocks, and looks nets up in indexes, to be fast on large designs.

These check that no use of a net is missed, and that the work grows with the design and not
with its square.
"""

import sys

import pytest

from abut.connections import block_connections, notes
from abut.frontend import load_design
from abut.planner import plan_feedthroughs
from abut.rewrite import rewrite
from abut.routes import parse_routes
from conftest import EMPTY, SINK, SOURCE, routes


def uses(net) -> tuple[list[str], list[str]]:
    return [u.place for u in net.other_reads], [u.place for u in net.other_drivers]


def test_hierarchical_names_inside_blocks_are_uses(write_sv):
    files = write_sv(
        source=SOURCE,
        deep="module deep (output logic q);\n    assign q = top.n[2];\n"
             "    assign top.m = 1'b1;\nendmodule\n",
        outer="module outer ();\n    logic q;\n    deep u_d (.q(q));\nendmodule\n",
        top="module top ();\n    logic [3:0] n;\n    logic m;\n"
            "    source #(.W(4)) u_s (.o(n));\n    outer u_o ();\nendmodule\n")
    design = load_design(files, "top")
    (use,) = design.nets["n"].other_reads
    assert (use.place, use.part.low, use.part.width) == ("deep.sv:2", 2, 1)
    assert uses(design.nets["m"]) == ([], ["deep.sv:3"])


def test_hierarchical_names_from_other_blocks_into_a_wrapper(write_sv):
    files = write_sv(
        source=SOURCE, sink=SINK,
        spy="module spy (output logic q);\n    assign q = top.u_w.n;\nendmodule\n",
        wrap="module wrap ();\n    logic n;\n    source u_s (.o(n));\n    sink u_k (.i(n));\n"
             "endmodule\n",
        top="module top ();\n    wrap u_w ();\n    spy u_spy (.q());\nendmodule\n")
    design = load_design(files, "top", open_modules=["wrap"])
    assert uses(design.wrappers["u_w"].nets["n"]) == (["spy.sv:2"], [])


def test_a_module_inside_a_module_uses_its_nets_by_plain_names(write_sv):
    files = write_sv(
        source=SOURCE, sink=SINK,
        top="module top ();\n    logic n;\n"
            "    module nested (output logic q);\n        assign q = n;\n    endmodule\n"
            "    source u_s (.o(n));\n    sink u_k (.i(n));\n    nested u_n (.q());\nendmodule\n")
    assert uses(load_design(files, "top").nets["n"]) == (["top.sv:4"], [])


def test_logic_in_the_module_and_in_its_generate_blocks_is_still_found(write_sv):
    files = write_sv(
        source=SOURCE, sink=SINK,
        top="module top ();\n    logic n, m, k;\n"
            "    source u_s (.o(n));\n"
            "    sink u_k (.i(n & m));\n"
            "    if (1) begin : g\n        sink u_g (.i(n));\n        assign k = n;\n    end\n"
            "    always_comb m = n;\n"
            "    function automatic logic f(); return n; endfunction\n"
            "endmodule\n")
    nets = load_design(files, "top").nets
    assert uses(nets["n"]) == (["top.sv:4", "top.sv:6", "top.sv:7", "top.sv:9", "top.sv:10"], [])
    assert uses(nets["m"]) == (["top.sv:4"], ["top.sv:9"])
    assert uses(nets["k"]) == ([], ["top.sv:7"])


def test_names_in_a_block_that_match_a_net_are_not_uses(write_sv):
    files = write_sv(
        source=SOURCE,
        block="module block (input logic n, output logic q);\n    assign q = n;\nendmodule\n",
        top="module top ();\n    logic n, q;\n    source u_s (.o(n));\n"
            "    block u_b (.n(n), .q(q));\nendmodule\n")
    nets = load_design(files, "top").nets
    assert uses(nets["n"]) == uses(nets["q"]) == ([], [])


def work(run) -> int:
    """How many lines of abut a call runs, which unlike the time is always the same."""
    count = 0

    def trace(frame, event, _):
        nonlocal count
        if "abut" not in frame.f_globals.get("__name__", ""):
            return None
        count += event == "line"
        return trace

    before = sys.gettrace()
    sys.settrace(trace)
    try:
        run()
    finally:
        sys.settrace(before)
    return count


def test_statements_inside_blocks_add_no_work(write_sv):
    def loading(lines: int) -> int:
        logic = "".join(f"        r = r ^ i;  // {n}\n" for n in range(lines))
        files = write_sv(
            source=SOURCE,
            block="module block (input logic i);\n    logic r;\n    always_comb begin\n"
                  f"        r = i;\n{logic}    end\nendmodule\n",
            top="module top ();\n    logic n;\n    source u_s (.o(n));\n    block u_b (.i(n));\n"
                "endmodule\n")
        return work(lambda: load_design(files, "top"))

    assert loading(200) == loading(1)


@pytest.mark.parametrize("wrapped", [False, True])
def test_work_grows_with_the_number_of_nets(write_sv, wrapped):
    def flow(count: int) -> int:
        """Route `count` nets, all with the same blocks, inside a wrapper or not."""
        nets = range(count)
        logic = "".join(f"    logic n{i};\n" for i in nets)
        blocks = ("".join(f"    source u_s{i} (.o(n{i}));\n" for i in nets)
                  + "    empty u_e ();\n"
                  + "".join(f"    sink u_k{i} (.i(n{i}));\n" for i in nets))
        connections = ", ".join(f".n{i}(n{i})" for i in nets)
        ports = ", ".join(f"output logic n{i}" for i in nets)
        files = write_sv(
            source=SOURCE, sink=SINK, empty=EMPTY,
            top=f"module wrap ({ports});\n{blocks}endmodule\n"
                f"module top ();\n{logic}    wrap u_w ({connections});\nendmodule\n"
            if wrapped else f"module top ();\n{logic}{blocks}endmodule\n")
        inside = "u_w." if wrapped else ""
        spec = parse_routes(routes(*(
            {"net": f"n{i}", "via": [f"{inside}u_e"]} for i in nets)))

        def run():
            design = load_design(files, "top", open_instances=spec.wrappers())
            plan = plan_feedthroughs(design, spec)
            rewrite(design, plan)
            block_connections(design, plan)
            notes(design)

        return work(run)

    assert flow(160) < 5 * flow(40)  # 4 times the nets; their square is 16 times as much
