"""Planner cases beyond the 2x2 example, and the errors for unsupported cases."""

from __future__ import annotations

import pytest

from abut.check import check_abutment
from abut.errors import AbutError
from abut.floorplan import parse_floorplan
from abut.frontend import load_design
from abut.planner import plan_feedthroughs

from conftest import EMPTY, SINK, SOURCE, route_to, trace_to_source


def place(top="top", **cells):
    return {"top": top,
            "placement": {name: {"row": r, "col": c} for name, (r, c) in cells.items()}}


def test_shared_feedthrough_for_two_sinks(write_sv, tmp_path):
    #   u_s  u_f  u_t1
    #        u_t2
    # One net from u_s to u_t1 and u_t2; both paths pass u_f, which gets one feedthrough.
    top = """
    module top ();
        logic [3:0] n;
        source #(4) u_s  (.o(n));
        empty       u_f  ();
        sink   #(4) u_t1 (.i(n));
        sink   #(4) u_t2 (.i(n));
    endmodule
    """
    sources = write_sv(top=top, source=SOURCE, sink=SINK, empty=EMPTY)
    fp = place(u_s=(0, 0), u_f=(0, 1), u_t1=(0, 2), u_t2=(1, 1))
    plan, _, out = route_to(sources, fp, tmp_path / "out")

    assert [(ft.instance, ft.width) for ft in plan.feedthroughs] == [("u_f", 4)]
    assert check_abutment(out, parse_floorplan(fp)) == []
    for sink in ("u_t1", "u_t2"):
        assert trace_to_source(out, sink, "i") == ("u_s", "o")


def test_chain_of_feedthroughs(write_sv, tmp_path):
    #   u_s  u_f1  u_f2  u_t
    top = """
    module top ();
        logic n;
        source u_s  (.o(n));
        empty  u_f1 ();
        empty2 u_f2 ();
        sink   u_t  (.i(n));
    endmodule
    """
    empty2 = EMPTY.replace("module empty", "module empty2")
    sources = write_sv(top=top, source=SOURCE, sink=SINK, empty=EMPTY, empty2=empty2)
    fp = place(u_s=(0, 0), u_f1=(0, 1), u_f2=(0, 2), u_t=(0, 3))
    plan, _, out = route_to(sources, fp, tmp_path / "out")

    assert [ft.instance for ft in plan.feedthroughs] == ["u_f1", "u_f2"]
    assert check_abutment(out, parse_floorplan(fp)) == []
    assert trace_to_source(out, "u_t", "i") == ("u_s", "o")


def test_multiply_instantiated_module_needs_uniquification(write_sv):
    top = """
    module top ();
        logic n;
        source u_s (.o(n));
        empty  u_f ();
        empty  u_g ();
        sink   u_t (.i(n));
    endmodule
    """
    sources = write_sv(top=top, source=SOURCE, sink=SINK, empty=EMPTY)
    fp = parse_floorplan(place(u_s=(0, 0), u_f=(0, 1), u_t=(0, 2), u_g=(1, 0)))
    with pytest.raises(AbutError, match="uniquification"):
        plan_feedthroughs(load_design(sources, "top"), fp)


def test_unplaced_instance(write_sv):
    top = """
    module top ();
        logic n;
        source u_s (.o(n));
        sink   u_t (.i(n));
    endmodule
    """
    sources = write_sv(top=top, source=SOURCE, sink=SINK)
    with pytest.raises(AbutError, match="not placed.*u_t"):
        plan_feedthroughs(load_design(sources, "top"), parse_floorplan(place(u_s=(0, 0))))


def test_overlapping_placement():
    with pytest.raises(AbutError, match="both placed"):
        parse_floorplan(place(u_a=(0, 0), u_b=(0, 0)))


def test_design_errors_are_reported(write_sv):
    sources = write_sv(top="module top (); undeclared u_x (); endmodule")
    with pytest.raises(AbutError, match="errors"):
        load_design(sources, "top")
