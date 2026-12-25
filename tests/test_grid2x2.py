"""The MVP: route a_to_d from u_a to u_d through u_b in a 2x2 grid."""

import tomllib

import pytest

from abut.cli import main
from abut.errors import AbutError

from conftest import EXAMPLES, route_to, routes, trace_to_source

EXAMPLE = EXAMPLES / "grid2x2"
SOURCES = sorted((EXAMPLE / "rtl").glob("*.sv"))
ROUTES = tomllib.loads((EXAMPLE / "routes.toml").read_text())


def test_route_through_b(tmp_path):
    plan, written, out = route_to(SOURCES, ROUTES, tmp_path)

    (ft,) = plan.feedthroughs
    assert (ft.net, ft.instance, ft.width) == ("a_to_d", "u_b", 8)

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


def test_routing_twice_is_reported(tmp_path):
    _, first, _ = route_to(SOURCES, ROUTES, tmp_path / "1")
    with pytest.raises(AbutError, match="already been routed"):
        route_to(first, ROUTES, tmp_path / "2")


def test_via_c(tmp_path):
    plan, _, out = route_to(SOURCES, routes({"net": "a_to_d", "via": ["u_c"]}), tmp_path)
    assert [ft.instance for ft in plan.feedthroughs] == ["u_c"]
    assert trace_to_source(out, "u_d", "from_a") == ("u_a", "to_d")


def test_cli(tmp_path, capsys):
    args = ["-r", str(EXAMPLE / "routes.toml"), *map(str, SOURCES)]
    assert main(["plan", *args]) == 0
    assert "a_to_d: u_a -> u_b -> u_d" in capsys.readouterr().out
    assert main(["route", "-o", str(tmp_path), *args]) == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == [p.name for p in SOURCES]


def test_cli_refuses_to_overwrite_inputs(capsys):
    args = ["-r", str(EXAMPLE / "routes.toml"), *map(str, SOURCES)]
    assert main(["route", "-o", str(EXAMPLE / "rtl"), *args]) == 2
    assert "overwrite" in capsys.readouterr().err
