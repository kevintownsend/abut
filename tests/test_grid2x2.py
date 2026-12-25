"""The MVP: route a_to_d from u_a to u_d through u_b in a 2x2 grid."""

from __future__ import annotations

import tomllib

import pytest

from abut.check import check_abutment
from abut.cli import main
from abut.floorplan import load_floorplan, parse_floorplan
from abut.frontend import load_design

from conftest import EXAMPLES, route_to, trace_to_source

EXAMPLE = EXAMPLES / "grid2x2"
SOURCES = sorted((EXAMPLE / "rtl").glob("*.sv"))
FLOORPLAN = tomllib.loads((EXAMPLE / "floorplan.toml").read_text())


def test_input_violates_abutment():
    fp = load_floorplan(EXAMPLE / "floorplan.toml")
    violations = check_abutment(load_design(SOURCES, "top"), fp)
    assert [(v.net, v.driver, v.sink) for v in violations] == [("a_to_d", "u_a", "u_d")]


def test_route_through_b(tmp_path):
    plan, written, out = route_to(SOURCES, FLOORPLAN, tmp_path)

    (ft,) = plan.feedthroughs
    assert (ft.net, ft.instance, ft.width) == ("a_to_d", "u_b", 8)

    # The output elaborates cleanly and obeys the floorplan.
    assert check_abutment(out, parse_floorplan(FLOORPLAN)) == []

    # u_a drives u_b, and u_b drives u_d.
    assert {(c.instance, c.port) for c in out.nets["a_to_d"].connections} == {
        ("u_a", "to_d"), ("u_b", "ft_a_to_d_in")}
    assert {(c.instance, c.port) for c in out.nets["a_to_d__ft_u_b"].connections} == {
        ("u_b", "ft_a_to_d_out"), ("u_d", "from_a")}

    # Logically, u_d still reads what u_a drives.
    assert trace_to_source(out, "u_d", "from_a") == ("u_a", "to_d")

    # Only the module with the feedthrough and the top change.
    changed = {p.name for p in written if p.read_text() != (EXAMPLE / "rtl" / p.name).read_text()}
    assert changed == {"b.sv", "top.sv"}


def test_route_is_idempotent(tmp_path):
    _, first, _ = route_to(SOURCES, FLOORPLAN, tmp_path / "1")
    plan, _, _ = route_to(first, FLOORPLAN, tmp_path / "2")
    assert plan.is_empty


def test_via_c(tmp_path):
    floorplan = FLOORPLAN | {"route": [{"net": "a_to_d", "via": ["u_c"]}]}
    plan, _, out = route_to(SOURCES, floorplan, tmp_path)
    assert [ft.instance for ft in plan.feedthroughs] == ["u_c"]
    assert check_abutment(out, parse_floorplan(floorplan)) == []
    assert trace_to_source(out, "u_d", "from_a") == ("u_a", "to_d")


def test_without_route_hint_takes_a_shortest_path(tmp_path):
    floorplan = {k: v for k, v in FLOORPLAN.items() if k != "route"}
    plan, _, out = route_to(SOURCES, floorplan, tmp_path)
    (ft,) = plan.feedthroughs
    assert ft.instance in {"u_b", "u_c"}
    assert check_abutment(out, parse_floorplan(floorplan)) == []


def test_cli(tmp_path, capsys):
    args = ["-f", str(EXAMPLE / "floorplan.toml"), *map(str, SOURCES)]
    assert main(["check", *args]) == 1
    assert main(["route", "-o", str(tmp_path), *args]) == 0
    assert "a_to_d: u_a -> u_b -> u_d" in capsys.readouterr().out
    outputs = [str(tmp_path / p.name) for p in SOURCES]
    assert main(["check", "-f", str(EXAMPLE / "floorplan.toml"), *outputs]) == 0


def test_cli_refuses_to_overwrite_inputs(capsys):
    args = ["-f", str(EXAMPLE / "floorplan.toml"), *map(str, SOURCES)]
    assert main(["route", "-o", str(EXAMPLE / "rtl"), *args]) == 2
    assert "overwrite" in capsys.readouterr().err
