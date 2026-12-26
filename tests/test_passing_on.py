"""Blocks that read a net and also pass it on."""

import pytest

from abut.cli import main
from abut.errors import AbutError
from conftest import route_to, routes

TILE = """module tile (input logic clk, input logic en, input logic [7:0] d);
endmodule
"""
ROW = """module top (input logic clk);
    logic [7:0] n;
    logic       e;
    source u_s (.o(n), .e(e));
    tile   u_t0 (.clk(clk), .en(e), .d(n));
    tile   u_t1 (.clk(clk), .en(e), .d(n));
    tile   u_t2 (.clk(clk), .en(e), .d(n));
    other  u_f (.i(n));
endmodule
"""
SOURCE = """module source (output logic [7:0] o, output logic e);
    assign o = 8'd3;
    assign e = 1'b1;
endmodule
"""
OTHER = "module other (input logic [7:0] i);\nendmodule\n"
SHARED = ({"name": "tile", "layout": "shared", "clock": "clk"},)


@pytest.fixture
def design(write_sv):
    def write(top: str = ROW):
        return write_sv(top=top, tile=TILE, source=SOURCE, other=OTHER)
    return write


def readers(design, net: str) -> set[str]:
    return {f"{c.instance}.{c.port}" for c in design.nets[net].sinks}


def error(sources, spec, tmp_path, match):
    with pytest.raises(AbutError, match=match):
        route_to(sources, spec, tmp_path / "out")


def test_row_of_blocks_that_read_the_net(design, tmp_path):
    spec = routes({"net": "e", "via": ["u_t0", "u_t1"]}, modules=SHARED)
    plan, written, routed = route_to(design(), spec, tmp_path / "out")
    assert plan.routes[0].paths == {
        "u_t0": ["u_s", "u_t0"],
        "u_t1": ["u_s", "u_t0", "u_t1"],
        "u_t2": ["u_s", "u_t0", "u_t1", "u_t2"],
    }
    assert [readers(routed, n) for n in ("e", "e__ft_u_t0", "e__ft_u_t1")] == [
        {"u_t0.en"}, {"u_t1.en"}, {"u_t2.en"}]
    # The block's own port is the input of its feedthrough.
    ports = routed.modules["tile"].port_names
    assert "ft_e_out" in ports and "ft_e_in" not in ports
    tile = next(p for p in written if p.name == "tile.sv").read_text()
    assert "assign ft_e_out = en;" in tile


def test_readers_on_the_way_need_not_be_listed(design, tmp_path):
    spec = routes({"net": "e", "via": ["u_t0", "u_t1"], "to": ["u_t2"]}, modules=SHARED)
    plan, _, _ = route_to(design(), spec, tmp_path / "out")
    assert set(plan.routes[0].paths) == {"u_t0", "u_t1", "u_t2"}


def test_routes_that_branch_at_a_reader(design, tmp_path):
    spec = routes({"net": "n", "via": ["u_t0"], "to": ["u_f"]},
                  {"net": "n", "via": ["u_t0", "u_t1"], "to": ["u_t2"]}, modules=SHARED)
    plan, _, routed = route_to(design(), spec, tmp_path / "out")
    assert len(plan.feedthroughs) == 2
    assert readers(routed, "n__ft_u_t0") == {"u_t1.d", "u_f.i"}


def test_route_to_a_reader_that_another_route_passes_through(design, tmp_path):
    spec = routes({"net": "n", "via": ["u_t0", "u_t1"], "to": ["u_t2"]},
                  {"net": "n", "via": ["u_t0"], "to": ["u_t1", "u_f"]}, modules=SHARED)
    _, _, routed = route_to(design(), spec, tmp_path / "out")
    assert readers(routed, "n__ft_u_t0") == {"u_t1.d", "u_f.i"}


def test_registers_delay_only_what_is_beyond(design, tmp_path):
    spec = routes({"net": "e", "via": ["u_t0", "u_t1"], "registers": 1},
                  {"net": "n", "via": ["u_t0", "u_t1"], "to": ["u_t2"], "registers": 1},
                  modules=SHARED, aligned=(["e", "n"],))
    plan, written, _ = route_to(design(), spec, tmp_path / "out")
    assert plan.routes[0].latency == {"u_t0": 0, "u_t1": 1, "u_t2": 2}
    tile = next(p for p in written if p.name == "tile.sv").read_text()
    assert "ft_e_out <= en;" in tile and "ft_n_out <= d;" in tile


@pytest.mark.parametrize("connections", [".clk, .en, .d", ".*"])
def test_implicit_connections(design, tmp_path, connections):
    top = f"""module top (input logic clk, input logic en, input logic [7:0] d);
    tile u_t0 ({connections});
    tile u_t1 ({connections});
endmodule
"""
    spec = routes({"net": "d", "via": ["u_t0"]}, modules=SHARED)
    _, _, routed = route_to(design(top), spec, tmp_path / "out")
    assert readers(routed, "d") == {"u_t0.d"} and readers(routed, "d__ft_u_t0") == {"u_t1.d"}


def test_reader_on_the_way_to_an_output(design, tmp_path):
    top = """module top (output logic [7:0] y);
    source u_s (.o(y), .e());
    other  u_f (.i(y));
endmodule
"""
    spec = routes({"net": "y", "via": ["u_f"], "to": ["y"]})
    _, _, routed = route_to(design(top), spec, tmp_path / "out")
    assert readers(routed, "y__ft_u_s") == {"u_f.i"}
    assert [(d.instance, d.port) for d in routed.nets["y"].drivers] == [("u_f", "ft_y_out")]


WIDE = """module top ();
    logic [15:0] bus;
    source u_s (.o(bus[7:0]), .e());
    source u_h (.o(bus[15:8]), .e());
    other  u_f (.i(bus[7:0]));
    other  u_g (.i(bus[7:0]));
    other2 u_x (.i({bus[3:0], bus[3:0]}));
endmodule
"""


def test_part_of_a_net(design, tmp_path):
    top = WIDE.replace("    other2 u_x (.i({bus[3:0], bus[3:0]}));\n", "")
    spec = routes({"net": "bus[7:0]", "via": ["u_f"]},
                  modules=({"name": "other", "layout": "shared"},))
    _, written, routed = route_to(design(top), spec, tmp_path / "out")
    assert readers(routed, "bus__ft_u_f") == {"u_g.i"}
    assert "assign ft_bus_7_0_out = i;" in next(
        p for p in written if p.name == "other.sv").read_text()


def test_port_that_reads_only_some_of_the_bits(write_sv, tmp_path):
    sources = write_sv(top=WIDE, source=SOURCE, other=OTHER,
                       other2=OTHER.replace("other", "other2"))
    error(sources, routes({"net": "bus[7:0]", "via": ["u_x"], "to": ["u_g"]}), tmp_path,
          r"one port of u_x must connect to exactly `bus\[7:0\]`, but the 8-bit port i reads "
          r"`bus\[3:0\]`")


def test_only_some_instances_of_a_layout_read_the_net(design, tmp_path):
    top = ROW.replace(".en(e), .d(n));\n    tile   u_t2", ".en(1'b0), .d(n));\n    tile   u_t2")
    entry = {"net": "e", "via": ["u_t0", "u_t1"]}
    error(design(top), routes(entry, modules=SHARED), tmp_path,
          "cannot continue a new input in u_t1 and the module's own port `en` in another")
    # With different names, each instance leaves one unused.
    entry["via"] = ["u_t0", {"instance": "u_t1", "feedthrough": "pass"}]
    plan, _, _ = route_to(design(top), routes(entry, modules=SHARED), tmp_path / "out")
    assert plan.unused(plan.layouts[0])["u_t0"] == ["pass"]


@pytest.mark.parametrize("entries, message", [
    ([{"net": "e", "via": ["u_t0", "u_t1", "u_t2"]}],
     "goes to nothing beyond u_t2; leave u_t2 out of `via`"),
    ([{"net": "e", "via": ["u_t0", "u_t1"], "to": ["u_t0"]}], "goes to nothing beyond u_t1"),
    ([{"net": "n", "via": ["u_t0", "u_t1"], "to": ["u_t2"]},
      {"net": "n", "via": ["u_t1"], "to": ["u_f"]}], "must form a tree"),
    ([{"net": "n", "via": ["u_t0", "u_t1"], "to": ["u_t2"]},
      {"net": "n", "via": ["u_f"], "to": ["u_t1"]}], "must form a tree"),
])
def test_impossible_routes(design, tmp_path, entries, message):
    modules = ({"name": "tile", "layout": "unique"},)
    error(design(), routes(*entries, modules=modules), tmp_path, message)


def test_report(design, tmp_path, capsys):
    spec = tmp_path / "routes.toml"
    spec.write_text('top = "top"\n[[module]]\nname = "tile"\nlayout = "shared"\n'
                    '[[route]]\nnet = "e"\nvia = ["u_t0", "u_t1"]\n')
    sources = [str(p) for p in design()]
    assert main(["plan", "-r", str(spec), *sources]) == 0
    out = capsys.readouterr().out
    assert "e: u_s -> u_t0\ne: u_s -> u_t0 -> u_t1\ne: u_s -> u_t0 -> u_t1 -> u_t2\n" in out
    assert "feedthrough in u_t0 (tile): en -> ft_e_out, 1 bit(s)" in out
