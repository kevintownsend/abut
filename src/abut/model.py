"""The design model that the planner and the rewriter work on.

The model is independent of pyslang: the frontend fills it in, and nothing
downstream of the frontend imports pyslang. It describes one module: its child
instances and the nets that connect them. That is the top module, and a wrapper
that is opened, to reach the blocks inside it, has a `Design` of its own.

Instances are named by their path from the top module, such as `u_cl.u_l`. Nets
have the name they have in their module.

Each element keeps the source locations the rewriter needs to edit the original
text. A `file` of None means the text comes from a macro or an included file, so
it cannot be edited.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator
from dataclasses import dataclass, field, replace
from enum import Enum
from functools import cached_property
from pathlib import Path

from .parts import NetType, Part

# Stands for the module's own port where a connection or a path names an instance.
PORT = "(port)"
# The same, for an output that the planner adds to a wrapper.
NEW_OUTPUT = "(new output)"


class Direction(Enum):
    IN = "input"
    OUT = "output"
    INOUT = "inout"


@dataclass(frozen=True)
class Span:
    """A byte range [start, end) in a source file."""

    file: Path | None
    start: int
    end: int


@dataclass
class Connection:
    """A net of the module, or a part of one, in the connection of an instance's port.

    A port has several of these if it connects to a concatenation.

    A net that is a port of the module has one for that port too, with `PORT` as its
    instance. Its direction is as the net sees it: an input of the module drives the net.
    """

    instance: str
    port: str
    direction: Direction
    width: int  # of the port
    part: Part  # the bits of the net
    # To connect another net, write its name, formatted with `template`, over `expr`:
    #   .p(n)  replace the name `n`, which keeps any select or cast around it
    #   .p     insert `(net)` after the name
    #   .*     insert `, .p(net)` at the end of the list; it takes precedence over `.*`
    expr: Span
    template: str = "{}"
    # The lowest bit of the port that `part` connects to, or None if that is not simple.
    port_low: int | None = 0
    # The name with its selects, or the same as `expr` if there is no name to replace.
    whole: Span = Span(None, 0, 0)
    sign_extended: bool = False  # to a wider port, which a concatenation would not be


@dataclass
class Copy:
    """A net, or a part of one, that a plain `assign` gives another name.

    It is much like an instance that passes some bits on. An `assign` from a concatenation has
    one of these for each net in it, and one to a concatenation has several targets. In the
    connections, `port_low` counts from the lowest bit of the source.
    """

    name: str  # such as `(assign at top.sv:5)`, in place of an instance
    source: Connection  # on the net that it reads
    targets: list[tuple[str, Connection]]  # on the nets that it drives, with their names
    start: int  # of the whole statement


@dataclass(frozen=True)
class Use:
    """A place other than a port connection that uses a net, as `file:line`."""

    place: str
    part: Part
    missing: bool = False  # it is a port of an instance without source, which may drive the net


@dataclass(frozen=True)
class Declaration:
    """A net's declaration, to declare other nets of the same type."""

    type: str | None  # the text before the name, or None if it cannot be repeated
    dimensions: str  # the text after the name
    span: Span  # the whole statement


@dataclass
class Net:
    """A net (or variable) declared in the module."""

    name: str
    type: NetType
    declaration: Declaration
    connections: list[Connection] = field(default_factory=list)
    # Where anything but a port of a direct child instance or a `Copy` uses the net: logic in
    # the module, instances in generate blocks or without source, hierarchical references.
    # The rewriter cannot move these.
    other_reads: list[Use] = field(default_factory=list)
    other_drivers: list[Use] = field(default_factory=list)

    @property
    def is_top_port(self) -> bool:
        return any(c.instance == PORT for c in self.connections)

    @property
    def whole(self) -> Part:
        return Part(0, self.type.width)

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
    file: Path | None
    port_names: set[str]
    ports_end: int | None  # end of the last ANSI port, None if no ANSI ports
    ports_close: int | None  # the `)` closing the port list
    endmodule: int  # the `endmodule` keyword
    start: int  # the whole definition, for copying it
    end: int
    can_copy: bool  # False if the text at its start, end or name cannot be edited
    name_spans: list[tuple[int, int]]  # its name, in the header and after `endmodule :`
    instance_count: int  # number of instances of it in the whole design


@dataclass
class Instance:
    """A child instance of the module."""

    name: str  # its path from the top module
    module: str
    file: Path | None
    close_paren: int  # the `)` closing its port connections
    has_connections: bool
    uses_ordered_ports: bool
    module_name: Span  # `mod` in `mod u_x (...), u_y (...);`, shared by u_x and u_y
    parameters: tuple[tuple[str, str], ...]  # names and values


@dataclass
class Design:
    top: str  # the module's name
    top_file: Path | None
    decl_insert: int  # where new net declarations go
    instances: dict[str, Instance]
    modules: dict[str, ModuleDef]
    nets: dict[str, Net]
    files: list[Path]
    definitions: set[str]  # the names of all modules
    # Instances in the module's generate blocks, as `u_x at file:line`. The rest of the
    # model leaves them out.
    generated: list[str]
    # Instances in the module that have no source for their module, with its name. The rest of
    # the model leaves them out too.
    missing: dict[str, str] = field(default_factory=dict)
    # The names of all modules without source, wherever they are. Only the top module has them.
    missing_modules: list[str] = field(default_factory=list)
    copies: dict[str, Copy] = field(default_factory=dict)
    # For each module, the modules that use it but are not in the top module's hierarchy.
    other_users: dict[str, list[str]] = field(default_factory=dict)
    path: str = ""  # of the instance it describes; empty for the top module
    parent: Design | None = None
    wrappers: dict[str, Design] = field(default_factory=dict)  # the instances that are opened

    # The next two are indexes of `nets`, which does not change once the design is built.
    @cached_property
    def _holders(self) -> dict[int, Net]:
        return {id(c): net for net in self.nets.values() for c in net.connections}

    @cached_property
    def _by_port(self) -> dict[tuple[str, str], list[Connection]]:
        found: dict[tuple[str, str], list[Connection]] = {}
        for net in self.nets.values():
            for c in net.connections:
                found.setdefault((c.instance, c.port), []).append(c)
        return found

    def holder(self, connection: Connection) -> Net:
        """The net that has a connection."""
        return self._holders[id(connection)]

    def connections_to(self, instance: str, port: str) -> list[Connection]:
        """What one port of an instance connects to."""
        return self._by_port.get((instance, port), [])

    def scopes(self) -> Iterator[Design]:
        """This module and every opened wrapper in it."""
        yield self
        for wrapper in self.wrappers.values():
            yield from wrapper.scopes()

    def opened_to(self, paths: Collection[str]) -> Design:
        """The same design, with only these wrappers opened. It shares its nets."""
        return replace(self, wrappers={
            path: w.opened_to(paths) for path, w in self.wrappers.items() if path in paths})

    def qualified(self, name: str) -> str:
        """The name that the routes file uses for a net or an instance of this module."""
        return f"{self.path}.{name}" if self.path else name
