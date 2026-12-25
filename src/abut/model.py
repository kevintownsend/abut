"""The design model that the planner and the rewriter work on.

The model is independent of pyslang: the frontend fills it in, and nothing
downstream of the frontend imports pyslang. It describes the top module only:
its child instances and the nets that connect them. Each element keeps the
source locations the rewriter needs to edit the original text.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class Direction(Enum):
    IN = "input"
    OUT = "output"
    INOUT = "inout"


@dataclass(frozen=True)
class Span:
    """A byte range [start, end) in a source file."""

    file: Path
    start: int
    end: int


@dataclass
class Connection:
    """One instance port connected to a net of the top module."""

    instance: str
    port: str
    direction: Direction
    width: int
    expr: Span  # the connection's expression, e.g. `a_to_d` in `.from_a(a_to_d)`


@dataclass
class Net:
    """A net (or variable) declared in the top module."""

    name: str
    width: int
    is_top_port: bool
    connections: list[Connection] = field(default_factory=list)

    @property
    def drivers(self) -> list[Connection]:
        return [c for c in self.connections if c.direction is Direction.OUT]

    @property
    def sinks(self) -> list[Connection]:
        return [c for c in self.connections if c.direction is Direction.IN]


@dataclass
class ModuleDef:
    """A module definition, with the places a feedthrough is inserted."""

    name: str
    file: Path
    port_names: set[str]
    ports_end: int | None  # end of the last ANSI port, None if no ANSI ports
    ports_close: int | None  # the `)` closing the port list
    endmodule: int  # the `endmodule` keyword
    instance_count: int  # number of instances of it in the whole design


@dataclass
class Instance:
    """A child instance of the top module."""

    name: str
    module: str
    file: Path
    close_paren: int  # the `)` closing its port connections
    has_connections: bool
    uses_ordered_ports: bool


@dataclass
class Design:
    top: str
    top_file: Path
    decl_insert: int  # where new top-level net declarations go
    instances: dict[str, Instance]
    modules: dict[str, ModuleDef]
    nets: dict[str, Net]
    files: list[Path]
