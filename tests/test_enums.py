"""Feedthroughs for enums, which the plain bits of a feedthrough port do not convert to."""

import re

import pytest

from abut.errors import AbutError
from conftest import EMPTY, route_to, routes

BLOCKS = """
package p;
    typedef enum logic [1:0] {IDLE, BUSY, DONE} state_t;
endpackage
module src (output p::state_t o);
    assign o = p::BUSY;
endmodule
module snk (input p::state_t i);
endmodule
""" + EMPTY + EMPTY.replace("empty", "empty2")


@pytest.fixture
def design(write_sv):
    def write(top: str, cluster: str = ""):
        return write_sv(blocks=BLOCKS, cluster=cluster, top=top)
    return write


def squeezed(written, name: str) -> str:
    text = next(p for p in written if p.name == f"{name}.sv").read_text()
    return re.sub(r"\s+", " ", text)


# `route_to` reads the output back, and that fails if any conversion is not allowed.
def test_chain(design, tmp_path):
    sources = design("""
    module top ();
        p::state_t n;
        src u_s (.o(n));
        empty u_f ();
        empty2 u_g ();
        snk u_t (.i(n));
    endmodule
    """)
    _, written, _ = route_to(sources, routes({"net": "n", "via": ["u_f", "u_g"]}),
                             tmp_path / "out")
    text = squeezed(written, "top")
    assert "p::state_t n__ft_u_f;" in text
    assert ".ft_n_in(n), .ft_n_out({n__ft_u_f})" in text
    assert ".ft_n_in(n__ft_u_f), .ft_n_out({n__ft_u_g})" in text
    assert "snk u_t (.i(n__ft_u_g));" in text


def test_output_port_and_assign(design, tmp_path):
    sources = design("""
    module top (output p::state_t n_o);
        p::state_t n, copy;
        src u_s (.o(n_o));
        src u_s2 (.o(n));
        assign copy = n;
        empty u_f ();
        snk u_t (.i(copy));
    endmodule
    """)
    spec = routes({"net": "n_o", "via": ["u_f"], "to": ["n_o"]}, {"net": "n", "via": ["u_f"]})
    text = squeezed(route_to(sources, spec, tmp_path / "out")[1], "top")
    assert ".ft_n_o_in(n_o__ft_u_s), .ft_n_o_out({n_o})" in text
    assert "assign copy = n__ft_u_f;" in text


def test_one_bit_enum_and_array_element(design, tmp_path):
    sources = design("""
    typedef enum logic {OFF, ON} mode_t;
    module msrc (output mode_t o); assign o = ON; endmodule
    module msnk (input mode_t i); endmodule
    module top ();
        mode_t m;
        p::state_t [1:0] many;
        msrc u_m (.o(m));
        src u_s0 (.o(many[0]));
        src u_s1 (.o(many[1]));
        empty u_f ();
        msnk u_n (.i(m));
        snk u_t0 (.i(many[0]));
        snk u_t1 (.i(many[1]));
    endmodule
    """)
    spec = routes({"net": "m", "via": ["u_f"]}, {"net": "many[1]", "via": ["u_f"]})
    text = squeezed(route_to(sources, spec, tmp_path / "out")[1], "top")
    assert ".ft_m_out({m__ft_u_f})" in text
    assert ".ft_many_1_out({many__ft_u_f[1]})" in text


CLUSTER = """
`define STATE p::state_t
module cluster (input p::state_t n);
    empty u_f ();
    snk   u_i (.i(n));
endmodule
"""
NESTED = """
module top ();
    p::state_t n;
    src     u_s  (.o(n));
    cluster u_cl (.n(n));
    snk     u_t  (.i(n));
endmodule
"""
OUT_OF_WRAPPER = routes({"net": "n", "via": ["u_cl.u_f"], "to": ["u_cl.u_i", "u_t"]})


@pytest.mark.parametrize(("reader", "expected"), [
    (".i(n)", ".i(p::state_t'(ft_n_out))"),
    (".i", ".i(p::state_t'(ft_n_out))"),
    (".i(p::state_t'(n[1:0]))", None),
])
def test_reader_on_the_new_output_of_a_wrapper(design, tmp_path, reader, expected):
    """There is no net of the enum's type there, so the reader needs a cast."""
    cluster = CLUSTER.replace(".i(n)", reader)
    if reader == ".i":
        cluster = cluster.replace("p::state_t n)", "p::state_t i)")
    top = NESTED.replace(".n(n)", ".i(n)") if reader == ".i" else NESTED
    sources = design(top, cluster)
    if expected is None:
        expected = ".i(p::state_t'(ft_n_out[1:0]))"
    text = squeezed(route_to(sources, OUT_OF_WRAPPER, tmp_path / "out")[1], "cluster")
    assert f"snk u_i ({expected});" in text
    assert ".ft_n_out(ft_n_out)" in text


def test_through_a_wrapper_that_does_not_read_it(design, tmp_path):
    cluster = CLUSTER.replace("input p::state_t n", "").replace("snk   u_i (.i(n));", "")
    sources = design(NESTED.replace(".n(n)", ""), cluster)
    _, written, _ = route_to(sources, routes({"net": "n", "via": ["u_cl.u_f"]}), tmp_path / "out")
    assert ".ft_n_in(ft_n_in), .ft_n_out(ft_n_out)" in squeezed(written, "cluster")
    assert ".ft_n_out({n__ft_u_cl})" in squeezed(written, "top")


def test_type_that_cannot_be_repeated_in_a_cast(design, tmp_path):
    sources = design(NESTED, CLUSTER.replace("input p::state_t", "input `STATE"))
    with pytest.raises(AbutError, match=r"u_cl.u_i.i needs a cast .* cannot be repeated"):
        route_to(sources, OUT_OF_WRAPPER, tmp_path / "out")


def test_new_net_of_an_enum_written_in_place(design, tmp_path):
    sources = design("""
    module isrc (output logic o); assign o = 1'b1; endmodule
    module isnk (input logic i); endmodule
    module top ();
        enum logic {A, B} n;
        isrc u_s (.o({n}));
        empty u_f ();
        isnk u_t (.i(n));
    endmodule
    """)
    with pytest.raises(AbutError, match="with a typedef for any enum"):
        route_to(sources, routes({"net": "n", "via": ["u_f"]}), tmp_path / "out")
