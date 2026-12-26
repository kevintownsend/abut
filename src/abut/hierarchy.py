"""Follow nets through the ports of opened wrappers.

A net that enters a wrapper is another net inside it, with the name of the port.
`flatten` joins such nets into one, so that a design with wrappers can be read as
if its blocks were all in the top module.
"""

from dataclasses import dataclass, field, fields, replace

from .model import PORT, Connection, Design, Direction, Net, Use
from .parts import Part


@dataclass(kw_only=True)
class FlatConnection(Connection):
    """A connection of a flattened net. Its `part` is in bits of that net."""

    scope: Design = field(repr=False)  # the module it is in
    source: Connection = field(repr=False)
    shift: int  # from the bits of the net it has there to those of the flattened net


@dataclass(frozen=True)
class Inside:
    """What some bits of a net are inside a wrapper."""

    scope: Design
    net: Net
    part: Part


def outer_connections(scope: Design, net: Net) -> list[Connection]:
    """The wrapper's connections that a net inside it continues to, or [] if it does not.

    A net does not continue if a connection cannot be followed, such as `{2{n}}`.
    """
    own = next((c for c in net.connections if c.instance == PORT), None)
    if scope.parent is None or own is None or own.direction is Direction.INOUT:
        return []
    found = [c for n in scope.parent.nets.values() for c in n.connections
             if (c.instance, c.port) == (scope.path, own.port)]
    return [] if any(c.port_low is None for c in found) else found


def inside(scope: Design, connection: Connection, part: Part) -> Inside | None:
    """Follow bits of a net into an opened wrapper that it connects to."""
    wrapper = scope.wrappers.get(connection.instance)
    net = wrapper.nets.get(connection.port) if wrapper else None
    if wrapper is None or net is None or not outer_connections(wrapper, net):
        return None
    assert connection.port_low is not None  # or `outer_connections` is empty
    low = connection.port_low + part.low - connection.part.low
    return Inside(wrapper, net, Part(low, part.width))


def flatten(design: Design) -> Design:
    """The blocks and nets of a module and its opened wrappers, as one module.

    Each net has the name it has where it is highest. The wrappers stay in `instances`, but a
    net connects to one only if it cannot be followed inside.
    """
    nets: dict[str, Net] = {}
    for scope in design.scopes():
        for net in scope.nets.values():
            if not outer_connections(scope, net):
                name = scope.qualified(net.name)
                nets[name] = replace(net, name=name, connections=[], other_reads=[],
                                     other_drivers=[])
                _collect(nets[name], scope, net, net.whole, 0, entered=False)
    scopes = list(design.scopes())
    return replace(
        design,
        nets=nets,
        instances={name: i for scope in scopes for name, i in scope.instances.items()},
        modules={name: m for scope in scopes for name, m in scope.modules.items()},
        generated=[text for scope in scopes for text in scope.generated],
        wrappers={},
    )


def _collect(flat: Net, scope: Design, net: Net, window: Part, shift: int, entered: bool) -> None:
    """Add what uses the bits `window` of a net to the flattened net."""
    def shifted(part: Part) -> Part:
        found = part.common(window)
        return Part(found.low + shift, found.width)

    for c in net.connections:
        if (entered and c.instance == PORT) or not c.part.overlaps(window):
            continue
        part = c.part.common(window)
        found = inside(scope, c, part)
        # An output that logic in the wrapper drives has no block to follow it to.
        if found is None or (c.direction is Direction.OUT and any(
                u.part.overlaps(found.part) for u in found.net.other_drivers)):
            values = {f.name: getattr(c, f.name) for f in fields(Connection)}
            values["part"] = shifted(c.part)
            if c.instance == PORT and scope.path:
                values["instance"] = scope.path
            flat.connections.append(
                FlatConnection(**values, scope=scope, source=c, shift=shift))
        if found:
            _collect(flat, found.scope, found.net, found.part,
                     part.low + shift - found.part.low, entered=True)
    flat.other_reads += [Use(u.place, shifted(u.part)) for u in net.other_reads
                         if u.part.overlaps(window)]
    if not entered:
        flat.other_drivers += net.other_drivers
