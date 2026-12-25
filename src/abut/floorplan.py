"""The floorplan: where each instance sits, and which instances abut.

For now a floorplan is a grid in which each instance fills one cell. Two
instances abut when their cells share an edge; cells that touch only at a
corner do not abut. Everything downstream works on the adjacency graph, so a
richer geometry (rectangles of any size, pins on edges) can replace the grid
without changing the planner.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import networkx as nx

from .errors import AbutError


@dataclass(frozen=True)
class Cell:
    row: int
    col: int

    def neighbors(self) -> list[Cell]:
        r, c = self.row, self.col
        return [Cell(r - 1, c), Cell(r + 1, c), Cell(r, c - 1), Cell(r, c + 1)]


@dataclass
class RouteConstraint:
    """User guidance for routing one net."""

    net: str
    via: list[str] = field(default_factory=list)  # instances to pass through, in order


@dataclass
class Floorplan:
    top: str
    placements: dict[str, Cell]
    routes: dict[str, RouteConstraint] = field(default_factory=dict)

    def adjacency(self) -> nx.Graph:
        """An undirected graph with an edge between every pair of abutting instances."""
        graph = nx.Graph()
        by_cell = {cell: name for name, cell in self.placements.items()}
        # Add nodes in sorted order so that routing is deterministic.
        graph.add_nodes_from(sorted(self.placements))
        for name in sorted(self.placements):
            for neighbor in self.placements[name].neighbors():
                if neighbor in by_cell:
                    graph.add_edge(name, by_cell[neighbor])
        return graph


def load_floorplan(path: Path) -> Floorplan:
    try:
        data = tomllib.loads(Path(path).read_text())
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise AbutError(f"cannot read floorplan {path}: {e}") from e
    return parse_floorplan(data, source=str(path))


def parse_floorplan(data: dict, source: str = "floorplan") -> Floorplan:
    def fail(msg: str):
        raise AbutError(f"{source}: {msg}")

    top = data.get("top")
    if not isinstance(top, str):
        fail("`top` must name the top module")

    placements: dict[str, Cell] = {}
    occupied: dict[Cell, str] = {}
    for name, pos in data.get("placement", {}).items():
        if not (isinstance(pos, dict) and isinstance(pos.get("row"), int)
                and isinstance(pos.get("col"), int)):
            fail(f"placement.{name} must be {{ row = <int>, col = <int> }}")
        cell = Cell(pos["row"], pos["col"])
        if cell in occupied:
            fail(f"{name} and {occupied[cell]} are both placed at row {cell.row}, col {cell.col}")
        placements[name] = cell
        occupied[cell] = name
    if not placements:
        fail("no instances are placed")

    routes: dict[str, RouteConstraint] = {}
    for entry in data.get("route", []):
        net = entry.get("net")
        if not isinstance(net, str):
            fail("each [[route]] needs a `net`")
        via = entry.get("via", [])
        for name in via:
            if name not in placements:
                fail(f"route for {net}: via instance {name} is not placed")
        routes[net] = RouteConstraint(net=net, via=list(via))

    return Floorplan(top=top, placements=placements, routes=routes)
