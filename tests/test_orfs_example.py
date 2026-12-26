"""Check the OpenROAD-flow-scripts example's floorplan, without OpenROAD.

Runs its Tcl files with stand-ins for OpenROAD's commands and checks the
geometry against the routed design.
"""

import re
import shutil
import subprocess
import tomllib
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

from abut.model import PORT
from conftest import EXAMPLES, route_to

pytestmark = pytest.mark.skipif(shutil.which("tclsh") is None, reason="tclsh is not installed")

GRID = EXAMPLES / "grid2x2"
ORFS = GRID / "orfs"
BLOCKS = ["a", "b", "c", "d"]

# ASAP7 (platforms/asap7/openRoad/make_tracks.tcl): offset and pitch of the
# tracks a pin on each layer has to be centered on.
TRACKS = {"M4": (Decimal("0.012"), Decimal("0.048")), "M5": (Decimal("0.012"), Decimal("0.048"))}
ROW = Decimal("0.27")

# Print each call's arguments as one line, rounded to the 1 nm grid.
STUBS = """
proc show { args } {
  foreach key {-pin_name -macro_name -layer} {
    if { [dict exists $args $key] } { puts -nonewline "[dict get $args $key] " }
  }
  foreach key {-location -pin_size} {
    if { [dict exists $args $key] } {
      foreach v [dict get $args $key] { puts -nonewline "[format %.4f $v] " }
    }
  }
  puts ""
}
proc place_pin { args } { show {*}$args }
proc place_macro { args } {
  if { [lsearch $args -exact] < 0 } { error "place_macro without -exact" }
  show {*}[lsearch -all -inline -not $args -exact]
}
"""


def area(makefile: str, name: str) -> list[Decimal]:
    (value,) = re.findall(rf"^export {name}\s*= (.*)$", (ORFS / makefile).read_text(), re.M)
    return [Decimal(v) for v in value.split()]


def run_tcl(script: str, **env: str) -> list[list[str]]:
    # ORFS sources these files from inside a procedure, so do the same.
    source = f"proc run {{}} {{ source {{{ORFS / script}}} }}\nrun"
    result = subprocess.run(["tclsh"], input=f"{STUBS}\n{source}\n",
                            env=env, capture_output=True, text=True, check=False)
    assert not result.stderr, result.stderr
    return [line.split() for line in result.stdout.splitlines()]


@pytest.fixture(scope="module")
def pins():
    """Block -> pin -> (layer, (x0, y0, x1, y1)), relative to the block."""
    die = " ".join(map(str, area("block.mk", "DIE_AREA")))
    result = {}
    for block in BLOCKS:
        result[block] = {}
        for name, layer, *numbers in run_tcl("pins.tcl", DESIGN_NAME=block, DIE_AREA=die):
            x, y, w, h = map(Decimal, numbers)
            assert name not in result[block]
            result[block][name] = (layer, (x - w / 2, y - h / 2, x + w / 2, y + h / 2))
    return result


@pytest.fixture(scope="module")
def macros():
    """Instance -> (x, y)."""
    return {name: (Decimal(x), Decimal(y)) for name, x, y in run_tcl("macros.tcl")}


@pytest.fixture(scope="module")
def design(tmp_path_factory):
    """The routed design."""
    routes = tomllib.loads((GRID / "routes.toml").read_text())
    return route_to(sorted((GRID / "rtl").glob("*.sv")), routes, tmp_path_factory.mktemp("out"))[2]


def overlap(a, b) -> tuple[Decimal, Decimal]:
    """Width and height of the overlap of two rectangles; negative if apart."""
    return min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])


def test_every_port_bit_has_a_pin(design, pins):
    ports = defaultdict(set)
    for net in design.nets.values():
        for c in net.connections:
            if c.instance == PORT:
                continue
            bits = [c.port] if c.width == 1 else [f"{c.port}[{i}]" for i in range(c.width)]
            ports[design.instances[c.instance].module].update(bits)
    assert {block: set(p) for block, p in pins.items()} == ports


def test_pins_fit_their_block(pins):
    die = area("block.mk", "DIE_AREA")
    for block, block_pins in pins.items():
        shapes = list(block_pins.items())
        for i, (name, (layer, shape)) in enumerate(shapes):
            assert overlap(shape, die) == (shape[2] - shape[0], shape[3] - shape[1]), name
            on_edge = [k for k in range(4) if shape[k] == die[k]]
            assert len(on_edge) == 1, f"{block}.{name} is not on one edge"
            # M4 runs horizontally, so its pins are on the left and right edges.
            assert layer == ("M4" if on_edge[0] in (0, 2) else "M5")
            for other, (other_layer, other_shape) in shapes[:i]:
                assert layer != other_layer or min(overlap(shape, other_shape)) < 0, (name, other)


def test_blocks_abut_inside_the_core(macros):
    _, _, w, h = area("block.mk", "DIE_AREA")
    x, y = macros["u_c"]
    assert macros == {"u_a": (x, y + h), "u_b": (x + w, y + h), "u_c": (x, y), "u_d": (x + w, y)}
    core = area("config.mk", "CORE_AREA")
    assert core[0] < x and core[1] < y and x + 2 * w < core[2] and y + 2 * h < core[3]


def test_nets_between_blocks_connect_by_abutment(design, pins, macros):
    abutted = set()
    for net in design.nets.values():
        if net.is_top_port:
            continue
        (driver,), (sink,) = net.drivers, net.sinks
        for i in range(net.type.width):
            shapes = []
            for c in (driver, sink):
                name = c.port if net.type.width == 1 else f"{c.port}[{i}]"
                layer, (x0, y0, x1, y1) = pins[design.instances[c.instance].module][name]
                x, y = macros[c.instance]
                shapes.append((layer, (x0 + x, y0 + y, x1 + x, y1 + y)))
            (layer1, a), (layer2, b) = shapes
            # They share the full width of the pin and nothing else.
            assert layer1 == layer2
            assert sorted(overlap(a, b)) == [0, Decimal("0.024")], f"{net.name}[{i}]"
        abutted.add(net.name)
    assert abutted == {"a_to_d", "a_to_b", "a_to_d__ft_u_b"}


def test_pins_are_on_tracks_in_the_block_and_the_top(design, pins, macros):
    for instance, at in macros.items():
        assert at[1] % ROW == 0
        for name, (layer, shape) in pins[design.instances[instance].module].items():
            axis = 1 if layer == "M4" else 0
            center = (shape[axis] + shape[axis + 2]) / 2
            offset, pitch = TRACKS[layer]
            assert (center - offset) % pitch == 0, f"{instance}.{name} in the block"
            assert (at[axis] + center - offset) % pitch == 0, f"{instance}.{name} in the top"


def test_m5_pins_clear_the_power_straps(pins):
    """pdn.tcl: a pair of straps 0.216 wide at 1.5 and 1.788 into the core, every 2.976."""
    core = area("block.mk", "CORE_AREA")
    straps = []
    x = core[0] + Decimal("1.5")
    while x < core[2]:
        straps += [x, x + Decimal("0.288")]
        x += Decimal("2.976")
    for block_pins in pins.values():
        for name, (layer, shape) in block_pins.items():
            if layer == "M5":
                assert all(shape[2] < s - Decimal("0.2") or shape[0] > s + Decimal("0.2")
                           for s in straps), name


def test_pin_metal_is_drawn(pins):
    """ASAP7's own map writes pins only as markers, which leaves gaps between the blocks."""
    lines = [line.split() for line in (ORFS / "layers.map").read_text().splitlines()
             if line and not line.startswith("#")]
    gds = {(layer, purpose): (number, datatype) for layer, purposes, number, datatype in lines
           if datatype == "0" for purpose in purposes.split(",")}
    for layer in {layer for block in pins.values() for layer, _ in block.values()}:
        assert gds[layer, "PIN"] == gds[layer, "NET"]
    for makefile in ("block.mk", "config.mk"):
        assert re.search(r"^export GDS_LAYER_MAP\s*= \S+/layers.map$",
                         (ORFS / makefile).read_text(), re.M)


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
@pytest.mark.parametrize("config", ["block.mk", "config.mk"])
def test_drc_workarounds(tmp_path, config):
    """They have to survive ASAP7's own settings, which ORFS reads after the design's."""
    lef = tmp_path / "platform" / "lef" / "asap7_tech_1x_201209.lef"
    lef.parent.mkdir(parents=True)
    lef.write_text("ENCLOSURE CUTCLASS V3 ABOVE EOL 0.02425 0.011 0.0 ;\n"
                   "EOLKEEPOUT 0.025 EXTENSION 0.048 0.02425 0.048 CORNERONLY ;\n"
                   "EOLKEEPOUT 0.05 EXTENSION 0.048 0.03225 0.048\n")
    makefile = tmp_path / "Makefile"
    makefile.write_text(f"""
.DEFAULT_GOAL := all
include {ORFS / config}
PLATFORM_DIR = {tmp_path}/platform
OBJECTS_DIR = {tmp_path}/objects
export TECH_LEF = $(PLATFORM_DIR)/lef/asap7_tech_1x_201209.lef
export DONT_USE_CELLS = *x1p*_ASAP7*
export DONT_USE_CELLS += SDF*
all: $(TECH_LEF)
\t@echo "LEF $$TECH_LEF"
\t@echo "DONT_USE $$DONT_USE_CELLS"
""")
    result = subprocess.run(["make", "-s", "-f", makefile],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    out = dict(line.split(" ", 1) for line in result.stdout.splitlines())
    assert "OR3x1_ASAP7*" in out["DONT_USE"].split()
    assert Path(out["LEF"]).read_text() == (
        "ENCLOSURE CUTCLASS V3 ABOVE EOL 0.02425 0.011 0.0 ;\n"
        "EOLKEEPOUT 0.025 EXTENSION 0.048 0.025 0.048 CORNERONLY ;\n"
        "EOLKEEPOUT 0.05 EXTENSION 0.048 0.033 0.048\n")
