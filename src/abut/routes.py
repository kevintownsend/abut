"""The routes file: which blocks each net passes through.

abut does not know where blocks are placed. The user, or a placement tool,
decides the path of each net; abut turns the paths into RTL.
"""

import tomllib
from dataclasses import dataclass
from pathlib import Path

from .errors import AbutError


@dataclass
class Route:
    """The path of one net from its driver to some or all of its sinks."""

    net: str
    via: list[str]  # instances to pass through, in order from the driver
    to: list[str] | None = None  # sink instances this route serves; None means all of them


@dataclass
class RouteSpec:
    top: str
    routes: list[Route]


def load_routes(path: Path) -> RouteSpec:
    try:
        data = tomllib.loads(Path(path).read_text())
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise AbutError(f"cannot read routes file {path}: {e}") from e
    return parse_routes(data, source=str(path))


def parse_routes(data: dict, source: str = "routes") -> RouteSpec:
    def fail(msg: str):
        raise AbutError(f"{source}: {msg}")

    def check_keys(table: dict, known: set[str], where: str) -> None:
        unknown = sorted(set(table) - known)
        if unknown:
            fail(f"unknown key(s) in {where}: {', '.join(unknown)}")

    def is_names(value) -> bool:
        return isinstance(value, list) and value != [] and all(isinstance(v, str) for v in value)

    check_keys(data, {"top", "route"}, "the file")
    top = data.get("top")
    if not isinstance(top, str):
        fail("`top` must name the top module")
    entries = data.get("route", [])
    if not (isinstance(entries, list) and all(isinstance(e, dict) for e in entries)):
        fail("routes must be written as [[route]] tables")

    routes = []
    for entry in entries:
        check_keys(entry, {"net", "via", "to"}, "a [[route]]")
        net = entry.get("net")
        if not isinstance(net, str):
            fail("each [[route]] needs a `net`")
        via = entry.get("via")
        if not is_names(via):
            fail(f"route for {net}: `via` must list the instances to pass through")
        if len(set(via)) != len(via):
            fail(f"route for {net}: `via` lists an instance twice")
        to = entry.get("to")
        if to is not None and not is_names(to):
            fail(f"route for {net}: `to` must list sink instances")
        routes.append(Route(net=net, via=via, to=to))
    return RouteSpec(top=top, routes=routes)
