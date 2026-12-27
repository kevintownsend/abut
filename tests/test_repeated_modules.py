"""Repeated modules: which instances share a layout, and what they leave unused."""

import os
import subprocess
import sys
import tomllib

import pytest

from abut.cli import main
from abut.errors import AbutError
from conftest import EXAMPLES, SINK, SOURCE, route_to, routes, trace_to_source

EXAMPLE = EXAMPLES / "tile_row"
SOURCES = sorted((EXAMPLE / "rtl").glob("*.sv"))
REUSE = tomllib.loads((EXAMPLE / "routes.toml").read_text())
ENTRIES = [{"net": r["net"], "via": r["via"]} for r in REUSE["route"]]
TILES = ["u_t0", "u_t1", "u_t2", "u_t3"]


def module(name="tile", **choice) -> dict:
    return {"name": name, **choice}


def group(name, *instances) -> dict:
    return {"name": name, "instances": list(instances)}


def modules_of(design) -> dict[str, str]:
    return {i: design.instances[i].module for i in TILES}


def unused(plan) -> dict[str, list[str]]:
    return {i: names for x in plan.layouts for i, names in plan.unused(x).items()}


def assert_connected(design) -> None:
    for i, tile in enumerate(TILES):
        assert trace_to_source(design, tile, "cmd") == ("u_ctrl", f"cmd{i}")
        assert trace_to_source(design, "u_collect", f"res{i}") == (tile, "res")


def test_one_layout_with_reused_feedthroughs(tmp_path):
    plan, written, out = route_to(SOURCES, REUSE, tmp_path)
    assert_connected(out)
    assert unused(plan) == {}
    assert set(modules_of(out).values()) == {"tile"}
    assert {p for p in out.modules["tile"].port_names if p.startswith("ft_")} == {
        f"ft_east{i}_{end}" for i in range(3) for end in ("in", "out")}
    changed = {p.name for p in written if p.read_text() != (EXAMPLE / "rtl" / p.name).read_text()}
    assert changed == {"tile.sv", "top.sv"}


def test_one_layout_with_unused_feedthroughs(tmp_path):
    spec = routes(*ENTRIES, modules=(module(layout="shared"),))
    plan, written, out = route_to(SOURCES, spec, tmp_path)
    assert_connected(out)
    assert unused(plan) == {
        "u_t0": ["res0", "res1", "res2"],
        "u_t1": ["cmd1", "res1", "res2"],
        "u_t2": ["cmd1", "cmd2", "res2"],
        "u_t3": ["cmd1", "cmd2", "cmd3"],
    }
    top = next(p for p in written if p.name == "top.sv").read_text()
    assert top.count("_in('0), ") == 12 and top.count("_out()") == 12


def test_one_net_with_different_names_along_its_path(tmp_path):
    # As if cmd3 crossed u_t0 from left to right, turned in u_t1, and went on.
    cmd3 = {"net": "cmd3", "feedthrough": "east0",
            "via": ["u_t0", {"instance": "u_t1", "feedthrough": "north0"}, "u_t2"]}
    res0 = {"net": "res0", "feedthrough": "east0",
            "via": ["u_t1", {"instance": "u_t2", "feedthrough": "north0"}]}
    spec = routes(cmd3, res0, modules=(module(layout="shared"),))
    plan, _, out = route_to(SOURCES, spec, tmp_path)
    assert_connected(out)
    assert {(ft.net, ft.instance, ft.name) for ft in plan.feedthroughs} == {
        ("cmd3", "u_t0", "east0"), ("cmd3", "u_t1", "north0"), ("cmd3", "u_t2", "east0"),
        ("res0", "u_t1", "east0"), ("res0", "u_t2", "north0")}
    assert unused(plan) == {"u_t0": ["north0"], "u_t3": ["east0", "north0"]}


def test_one_layout_per_instance(tmp_path):
    spec = routes(*ENTRIES, modules=(module(layout="unique"),))
    plan, written, out = route_to(SOURCES, spec, tmp_path)
    assert_connected(out)
    assert unused(plan) == {}
    assert modules_of(out) == {i: f"tile__{i}" for i in TILES}
    # The original stays as it was, and the copies follow it in the same file.
    tile = next(p for p in written if p.name == "tile.sv").read_text()
    assert tile.startswith((EXAMPLE / "rtl" / "tile.sv").read_text().rstrip())
    assert tile.count("endmodule : tile__u_t") == 4


def test_groups(tmp_path):
    groups = [group("tile", "u_t0", "u_t1"), group("tile_right", "u_t2", "u_t3")]
    plan, _, out = route_to(SOURCES, routes(*ENTRIES, modules=(module(groups=groups),)), tmp_path)
    assert_connected(out)
    assert modules_of(out) == {
        "u_t0": "tile", "u_t1": "tile", "u_t2": "tile_right", "u_t3": "tile_right"}
    assert unused(plan) == {
        "u_t0": ["res0"], "u_t1": ["cmd1"], "u_t2": ["res2"], "u_t3": ["cmd3"]}


def test_group_without_feedthroughs(tmp_path):
    groups = [group("tile_a", "u_t0"), group("tile_b", "u_t1", "u_t2", "u_t3")]
    spec = routes(ENTRIES[0], modules=(module(groups=groups),))
    _, _, out = route_to(SOURCES, spec, tmp_path)
    assert out.modules["tile_a"].port_names - out.modules["tile_b"].port_names == {
        "ft_cmd1_in", "ft_cmd1_out"}


def test_plan_reports_layouts_and_unused_feedthroughs(tmp_path, capsys):
    routes_file = tmp_path / "routes.toml"
    routes_file.write_text(
        'top = "top"\n[[module]]\nname = "tile"\nlayout = "shared"\n'
        '[[route]]\nnet = "cmd1"\nvia = ["u_t0"]\n'
    )
    assert main(["plan", "-r", str(routes_file), *map(str, SOURCES)]) == 0
    out = capsys.readouterr().out
    assert "module tile: 1 layout(s) for 4 instance(s)" in out
    assert "unused in u_t0" not in out
    assert "unused in u_t3: cmd1" in out


CMD1, CMD2 = ENTRIES[:2]
SHARED = module(layout="shared")


@pytest.mark.parametrize(("entries", "choice", "message"), [
    ([CMD1], module("nothing", layout="shared"), "no instances"),
    ([CMD1], module(groups=[group("a", "u_t0")]), "u_t1, u_t2, u_t3 is not in any group"),
    ([CMD1], module(groups=[group("a", *TILES), group("b", "u_t0")]), "more than one group"),
    ([CMD1], module(groups=[group("a", *TILES, "u_ctrl")]), "u_ctrl, which is not an instance"),
    ([CMD1], module(groups=[group("ctrl", *TILES)]), "already a module `ctrl`"),
    ([CMD1], module(groups=[group("a", *TILES[:2]), group("a", *TILES[2:])]), "already a group"),
    ([{**CMD1, "feedthrough": "f"}, {**CMD2, "feedthrough": "f"}], SHARED,
     "`cmd1` and `cmd2` both use feedthrough `f` in u_t0"),
])
def test_impossible_choices(entries, choice, message, tmp_path):
    with pytest.raises(AbutError, match=message):
        route_to(SOURCES, routes(*entries, modules=(choice,)), tmp_path)


# Two nets of different widths, and two instances of a module to pass through.
TWO_WIDTHS = """
module top ();
    logic [3:0] n;
    logic       m;
    source #(4) u_s1 (.o(n));
    source      u_s2 (.o(m));
    BLOCKS
    sink   #(4) u_t1 (.i(n));
    sink        u_t2 (.i(m));
endmodule
"""
BLOCK = """
(* keep *) module block #(parameter int P = 0) ();
endmodule : block // block
"""
SEPARATE = "block u_f (); block u_g ();"


def two_widths(write_sv, blocks=SEPARATE, block=BLOCK, **more):
    return write_sv(top=TWO_WIDTHS.replace("BLOCKS", blocks), source=SOURCE, sink=SINK,
                    block=block, **more)


def through_blocks(**choice) -> dict:
    return routes({"net": "n", "via": ["u_f"], "feedthrough": "a"},
                  {"net": "m", "via": ["u_g"], "feedthrough": "a"},
                  modules=(module("block", **choice),))


def test_feedthrough_with_two_widths(write_sv, tmp_path):
    sources = two_widths(write_sv)
    with pytest.raises(AbutError, match=r"`n` has 4 bit\(s\), but feedthrough `a`.* has 1"):
        route_to(sources, through_blocks(layout="shared"), tmp_path / "shared")
    # Copies are separate modules, so each can have its own width.
    _, written, out = route_to(sources, through_blocks(layout="unique"), tmp_path / "unique")
    assert trace_to_source(out, "u_t1", "i") == ("u_s1", "o")
    assert trace_to_source(out, "u_t2", "i") == ("u_s2", "o")
    text = next(p for p in written if p.name == "block.sv").read_text()
    assert text.count("(* keep *) module") == 3  # attributes are copied too
    assert "endmodule : block // block\n" in text


def test_one_net_with_two_names_in_a_block(write_sv, tmp_path):
    top = """
    module top ();
        logic n;
        source u_s  (.o(n));
        block  u_f  ();
        sink   u_t1 (.i(n));
        sink   u_t2 (.i(n));
    endmodule
    """
    sources = write_sv(top=top, source=SOURCE, sink=SINK, block=BLOCK)
    spec = routes({"net": "n", "via": ["u_f"], "to": ["u_t1"], "feedthrough": "a"},
                  {"net": "n", "via": ["u_f"], "to": ["u_t2"]})
    with pytest.raises(AbutError, match="both feedthrough `a` and `n` in u_f"):
        route_to(sources, spec, tmp_path / "out")


def test_parameters_must_match_within_a_group(write_sv, tmp_path):
    sources = two_widths(write_sv, "block #(1) u_f (); block #(2) u_g ();")
    with pytest.raises(AbutError, match="parameters differ"):
        route_to(sources, through_blocks(layout="shared"), tmp_path / "shared")
    _, _, out = route_to(sources, through_blocks(layout="unique"), tmp_path / "unique")
    assert dict(out.instances["u_g"].parameters) == {"P": "2"}


def test_instances_declared_together(write_sv, tmp_path):
    sources = two_widths(write_sv, "block u_f (), u_g ();")
    with pytest.raises(AbutError, match="separate statements"):
        route_to(sources, through_blocks(layout="unique"), tmp_path / "unique")
    groups = [group("both", "u_f", "u_g")]
    spec = routes({"net": "n", "via": ["u_f", "u_g"]}, modules=(module("block", groups=groups),))
    _, _, out = route_to(sources, spec, tmp_path / "group")
    assert {out.instances[i].module for i in ("u_f", "u_g")} == {"both"}
    assert trace_to_source(out, "u_t1", "i") == ("u_s1", "o")


def test_instances_outside_the_top(write_sv, tmp_path):
    wrapper = "module wrapper ();\n    block u_inner ();\nendmodule\n"
    sources = two_widths(write_sv, SEPARATE + " wrapper u_w ();", wrapper=wrapper)
    spec = routes({"net": "n", "via": ["u_f"]}, modules=(module("block", layout="shared"),))
    with pytest.raises(AbutError, match="1 more instance"):
        route_to(sources, spec, tmp_path / "shared")
    # With copies, the instance inside the wrapper keeps the original.
    _, _, out = route_to(sources, through_blocks(layout="unique"), tmp_path / "unique")
    assert "block" in out.definitions and out.instances["u_f"].module == "block__u_f"


OTHER_USERS = """
module other_chip ();
    if (1) begin : g
        block u_b ();
    end
endmodule
module unused_wrapper ();
    block u_b ();
    sink  u_t (.i(1'b0));
endmodule
"""


def test_modules_outside_the_top_that_use_an_edited_module(write_sv, tmp_path, capsys):
    """They are not in the design, so nothing else would tell that the edit reaches them."""
    top = """module top ();
    logic n;
    source u_s (.o(n));
    block  u_f ();
    sink   u_t (.i(n));
endmodule
"""
    sources = write_sv(top=top, source=SOURCE, sink=SINK, block=BLOCK, others=OTHER_USERS)
    path = tmp_path / "routes.toml"
    path.write_text('top = "top"\n[[route]]\nnet = "n"\nvia = ["u_f"]\n')
    assert main(["plan", "-r", str(path), *map(str, sources)]) == 0
    warnings = capsys.readouterr().err
    assert warnings.count("warning:") == 1  # `sink` gets no ports
    assert "module `block` gets feedthrough ports, but other_chip, unused_wrapper also use it" in (
        warnings)

    # A copy leaves the original for the others.
    spec = routes({"net": "n", "via": ["u_f"]}, modules=(module("block", layout="unique"),))
    plan, _, out = route_to(sources, spec, tmp_path / "unique")
    assert plan.warnings == []
    assert out.instances["u_f"].module == "block__u_f"

    # Without the others there is nothing to warn about.
    plan, _, _ = route_to(sources[:-1], routes({"net": "n", "via": ["u_f"]}), tmp_path / "out")
    assert plan.warnings == []


def test_module_named_by_a_macro_is_not_copied(write_sv, tmp_path):
    named = "`define NAME block\nmodule `NAME ();\nendmodule\n"
    sources = two_widths(write_sv, block=named)
    with pytest.raises(AbutError, match="module `block`"):
        route_to(sources, through_blocks(layout="unique"), tmp_path / "unique")
    # Editing it in place does not touch the name.
    spec = routes({"net": "n", "via": ["u_f"]}, modules=(module("block", layout="shared"),))
    _, _, out = route_to(sources, spec, tmp_path / "shared")
    assert trace_to_source(out, "u_t1", "i") == ("u_s1", "o")


def test_output_is_the_same_every_time(tmp_path):
    """Python orders sets of names differently in each run."""
    row = EXAMPLES / "tile_row"
    sources = sorted((row / "rtl").glob("*.sv"))
    found = set()
    for seed in "123":
        subprocess.run([sys.executable, "-c", "from abut.cli import main; main()", "route", "-r",
                        row / "routes.toml", "-o", tmp_path / seed, *sources],
                       env={**os.environ, "PYTHONHASHSEED": seed}, check=True, capture_output=True)
        found.add((tmp_path / seed / "top.sv").read_text())
    assert len(found) == 1
