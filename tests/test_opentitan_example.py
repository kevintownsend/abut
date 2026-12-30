"""Run the OpenTitan example's checks on a small design, without the download."""

import importlib.util
import re
import sys
from pathlib import Path

import pytest

from conftest import EXAMPLES

SCRIPT = EXAMPLES / "opentitan" / "run.py"
TILE_ROW = sorted((EXAMPLES / "tile_row" / "rtl").glob("*.sv"))


@pytest.fixture(scope="module")
def run():
    module_spec = importlib.util.spec_from_file_location("opentitan_run", SCRIPT)
    module = importlib.util.module_from_spec(module_spec)
    sys.modules[module_spec.name] = module  # its dataclasses look themselves up here
    module_spec.loader.exec_module(module)
    yield module
    del sys.modules[module_spec.name]


@pytest.fixture
def studied(run, tmp_path):
    """The small design, its routes, the script's results, and what abut wrote."""
    sources = run.Sources("top", [], TILE_ROW)
    results = run.study(sources, tmp_path)
    before = sources.load()
    return before, run.random_routes(before, 1), results, sources.moved_to(tmp_path / "out")


def test_study(run, studied):
    _, _, results, _ = studied
    bits = 8 * 8  # 8 connections between blocks, of 8 bits each
    ports = 6 * 1 + 4 * 8  # the clock of 6 blocks, and 4 outputs of the top module
    assert results["Connections between blocks"] == 8
    assert results["Can go through another block"] == 8
    assert results["Routes in one design"] == 8
    assert results["Input bits that go through a feedthrough"] == bits
    assert results["Input bits traced"] == bits + ports
    assert results["Input bits that cannot be traced"] == 0
    assert results["Wrong connections"] == 0


@pytest.mark.parametrize(("file", "old", "new", "problem"), [
    # An input on another block's feedthrough net.
    ("top.sv", r"\.res0\(res0__ft", ".res0(res1__ft", "came from"),
    # An input still on the original net: the right source, but not by way of the route.
    ("top.sv", r"\.cmd\(cmd0__ft_\w+\)", ".cmd(cmd0)", "does not reach"),
    # A feedthrough that carries what another one should.
    ("tile.sv", r"assign ft_res0_out = ft_res0_in;", "assign ft_res0_out = ft_res1_in;",
     "came from"),
])
def test_wrong_wiring_is_found(run, studied, file, old, new, problem):
    before, routes, _, after = studied
    assert run.compare(before, after.load(), routes).wrong == []
    path = next(f for f in after.files if f.name == file)
    text, count = re.subn(old, new, path.read_text())
    assert count == 1
    path.write_text(text)
    assert any(problem in w for w in run.compare(before, after.load(), routes).wrong)


def test_file_lists(run):
    for chip in run.CHIPS:
        sources = run.chip_sources(chip, Path("/ot"))
        assert len(set(sources.files)) == len(sources.files)
        # abut writes all files to one directory, so their names have to differ.
        assert len({f.name for f in sources.files}) == len(sources.files)
        assert sources.include_dirs and sources.defines
