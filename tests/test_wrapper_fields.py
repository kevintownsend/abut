"""Routes for a part of a net inside a wrapper whose port takes more of the net."""

import re

import pytest

from abut.cli import main
from abut.errors import AbutError
from conftest import route_to, routes

BLOCKS = """
package p;
    typedef struct packed {logic [1:0] state; logic [3:0] data;} req_t;
endpackage
module src (output p::req_t o);
    assign o = '0;
endmodule
module f1 (); endmodule
module f2 (); endmodule
module f3 (); endmodule
module two (input logic [1:0] i); endmodule
module two2 (input logic [1:0] i); endmodule
module four (input logic [3:0] i); endmodule
module all (input p::req_t i); endmodule
"""
CLUSTER = """
module cluster (input p::req_t req_i);
    f1   u_l ();
    two  u_f (.i(req_i.state));
    four u_b (.i(req_i.data));
endmodule
"""
TOP = """
module top ();
    p::req_t req;
    src     u_s  (.o(req));
    f2      u_x  ();
    cluster u_cl (.req_i(req));
    all     u_a  (.i(req));
endmodule
"""
STATE = {"net": "req.state", "via": ["u_cl.u_l"], "to": ["u_cl.u_f"]}


@pytest.fixture
def design(write_sv):
    def write(top: str = TOP, cluster: str = CLUSTER):
        return write_sv(blocks=BLOCKS, cluster=cluster, top=top)
    return write


def text_of(written, name: str) -> str:
    text = next(p for p in written if p.name == f"{name}.sv").read_text()
    return re.sub(r"\s+", " ", text)


def error(sources, spec, tmp_path, match):
    with pytest.raises(AbutError, match=match):
        route_to(sources, spec, tmp_path / "out")


def test_only_the_wrapper_changes(design, tmp_path):
    sources = design()
    plan, written, _ = route_to(sources, routes(STATE), tmp_path / "out")
    text = text_of(written, "cluster")
    assert "(.ft_req_state_in(req_i.state), .ft_req_state_out(req_i__ft_u_l.state))" in text
    assert "u_f (.i(req_i__ft_u_l.state))" in text and "u_b (.i(req_i.data))" in text
    assert text_of(written, "top") == re.sub(r"\s+", " ", TOP)
    assert plan.routes[0].paths == {"u_cl.u_f": ["u_s", "u_cl.u_l", "u_cl.u_f"]}


def test_two_fields_through_one_port(design, tmp_path):
    spec = routes(STATE, {"net": "req.data", "via": ["u_cl.u_l"], "to": ["u_cl.u_b"],
                          "registers": 1}, modules=({"name": "f1", "clock": "ck"},))
    cluster = CLUSTER.replace("req_i);", "req_i, input logic ck);").replace(
        "u_l ()", "u_l (.ck(ck))")
    top = TOP.replace("top ()", "top (input logic ck)").replace(
        ".req_i(req)", ".req_i(req), .ck(ck)")
    sources = design(top, cluster)
    blocks = next(s for s in sources if s.name == "blocks.sv")
    blocks.write_text(BLOCKS.replace("f1 ()", "f1 (input logic ck)"))
    plan, _, _ = route_to(sources, spec, tmp_path / "out")
    assert [(r.net, r.latency) for r in plan.routes] == [
        ("req.data", {"u_cl.u_b": 1}), ("req.state", {"u_cl.u_f": 0})]


def test_field_that_leaves_the_wrapper_again(design, tmp_path):
    top = TOP.replace("endmodule", "    two2 u_t (.i(req.state));\nendmodule")
    error(design(top), routes({**STATE, "to": ["u_cl.u_f", "u_t"]}), tmp_path,
          "u_cl.u_f reads a part of it there")
    plan, written, _ = route_to(design(top), routes({**STATE, "to": ["u_t"]}), tmp_path / "out")
    assert "u_cl (.req_i(req), .ft_req_state_out(req__ft_u_cl.state))" in text_of(written, "top")
    assert ".i(req_i.state)" in text_of(written, "cluster")
    assert plan.routes[0].paths == {"u_t": ["u_s", "u_cl.u_l", "u_t"]}


def test_wrapper_that_reads_a_copy(design, tmp_path):
    """The `assign` and the other block that reads the copy stay as they are."""
    top = TOP.replace("p::req_t req;", "p::req_t req, copy;\n    assign copy = req;").replace(
        "(req));\n    all ", "(copy));\n    all ").replace(".i(req)", ".i(copy)")
    plan, written, _ = route_to(design(top), routes(STATE), tmp_path / "out")
    assert text_of(written, "top") == re.sub(r"\s+", " ", top)
    assert plan.routes[0].paths == {"u_cl.u_f": ["u_s", "u_cl.u_l", "u_cl.u_f"]}
    entry = {**STATE, "via": ["u_x", "u_cl.u_l"]}
    error(design(top), routes(entry), tmp_path, "all of them need the same route")


def test_nested_wrappers(design, tmp_path):
    outer = """
    module outer (input p::req_t all_i);
        f3      u_g  ();
        cluster u_cl (.req_i(all_i));
    endmodule
    """
    top = TOP.replace("cluster u_cl (.req_i", "outer u_o (.all_i")
    sources = design(top, CLUSTER + outer)
    inside = {"net": "req.state", "via": ["u_o.u_cl.u_l"], "to": ["u_o.u_cl.u_f"]}
    _, written, _ = route_to(sources, routes(inside), tmp_path / "out")
    assert "cluster u_cl (.req_i(all_i));" in text_of(written, "cluster")
    outside = {**inside, "via": ["u_o.u_g", "u_o.u_cl.u_l"]}
    plan, written, _ = route_to(sources, routes(outside), tmp_path / "out")
    assert "u_cl (.req_i({all_i__ft_u_g.state, all_i.data}));" in text_of(written, "cluster")
    assert plan.routes[0].paths == {
        "u_o.u_cl.u_f": ["u_s", "u_o.u_g", "u_o.u_cl.u_l", "u_o.u_cl.u_f"]}


@pytest.mark.parametrize("via", [["u_x"], ["u_x", "u_cl.u_l"]])
def test_connection_that_has_to_be_split(design, tmp_path, via):
    plan, written, _ = route_to(design(), routes({**STATE, "via": via}), tmp_path / "out")
    assert "u_cl (.req_i({req__ft_u_x.state, req.data}))" in text_of(written, "top")
    assert plan.routes[0].paths == {"u_cl.u_f": ["u_s", *via, "u_cl.u_f"]}
    assert plan.splits[0].left == ["req.data"]


def test_field_with_a_route_inside_is_not_left(design, tmp_path):
    spec = routes({**STATE, "via": ["u_x"]},
                  {"net": "req.data", "via": ["u_cl.u_l"], "to": ["u_cl.u_b"]})
    plan, _, _ = route_to(design(), spec, tmp_path / "out")
    assert plan.splits[0].left == []


@pytest.mark.parametrize("net", ["req.state", "req.data"])
def test_another_route_that_moves_the_wrapper(design, tmp_path, net):
    """The field would take that route too, so its own route would not be what it says."""
    sink = "u_cl.u_f" if net == "req.state" else "u_cl.u_b"
    spec = routes({"net": "req", "via": ["u_x"], "to": ["u_cl"]},
                  {"net": net, "via": ["u_cl.u_l"], "to": [sink]})
    error(design(), spec, tmp_path, "another route already goes to u_cl.req_i")


def test_overlapping_parts_in_one_wrapper(design, tmp_path):
    cluster = CLUSTER.replace("endmodule", """
        f3   u_g ();
        two2 u_h (.i(req_i.data[1:0]));
    endmodule""")
    spec = routes({"net": "req.data", "via": ["u_cl.u_l"], "to": ["u_cl.u_b"]},
                  {"net": "req.data[1:0]", "via": ["u_cl.u_g"], "to": ["u_cl.u_h"]})
    plan, _, _ = route_to(design(cluster=cluster), spec, tmp_path / "out")
    assert [r.paths for r in plan.routes] == [
        {"u_cl.u_h": ["u_s", "u_cl.u_g", "u_cl.u_h"]},
        {"u_cl.u_b": ["u_s", "u_cl.u_l", "u_cl.u_b"]}]


def test_another_route_that_leaves_the_driver_later(write_sv, tmp_path):
    """Everything outside gets what leaves the wrapper, so both routes would go through u_l."""
    sources = write_sv(blocks=BLOCKS, top="""
    module maker (output p::req_t req_o);
        src u_s (.o(req_o));
        f1  u_l ();
    endmodule
    module top ();
        p::req_t req;
        maker u_m (.req_o(req));
        f2    u_x ();
        reads u_r (.req_i(req));
    endmodule
    module reads (input p::req_t req_i);
        f3  u_g ();
        all u_a (.i(req_i));
        two u_t (.i(req_i.state));
    endmodule
    """)
    spec = routes({"net": "req", "via": ["u_m.u_l"], "to": ["u_r.u_a"]},
                  {"net": "req.state", "via": ["u_r.u_g"], "to": ["u_r.u_t"]})
    error(sources, spec, tmp_path, "`req` leaves its wrapper after u_m.u_l, and `req.state` has "
          "some of the same bits")


def test_nets_notes_ports_that_cannot_be_split(design, capsys):
    def notes(*args) -> list[str]:
        assert main(["nets", "--top", "top", *args, *map(str, sources)]) == 0
        return [x for x in capsys.readouterr().out.splitlines() if x.startswith("note")]
    sources = design()
    assert notes("--open", "cluster") == []
    for source in sources:
        source.write_text(source.read_text().replace("struct packed", "struct").replace(
            "o = '0", "o = '{default: '0}"))
    whole, note = notes("--open", "cluster")
    assert whole.startswith("note: req cannot take a feedthrough: it is an unpacked struct")
    assert note == (
        "note: u_cl.req_i takes more than req.state, which u_cl.u_f reads, so a route for "
        "req.state alone can only go through blocks inside u_cl; abut cannot split the "
        "connection, because it is an unpacked array or struct")
    assert notes() == [whole]
