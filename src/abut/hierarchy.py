"""Follow nets through the ports of opened wrappers, and through plain assigns.

A net that enters a wrapper is another net inside it, with the name of the port, and
an `assign` can give a net a second name in the same module. `flatten` joins such
nets into one, so that a design can be read as if its blocks were all in the top
module, and connected directly.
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


@dataclass(frozen=True)
class Reader:
    """Something in a module that reads bits of a net, directly or through copies."""

    name: str  # the instance, or where logic reads it; see `port_name` for ports
    net: Net  # what it connects to
    part: Part  # the bits it reads there
    shift: int  # from those bits to the bits of the original net
    connection: Connection | None  # None for logic
    copy: str | None  # the first copy on the way


def port_name(net: str) -> str:
    """Stands for an output port that a route reaches through an `assign`."""
    return f"(port {net})"


def is_port(name: str) -> bool:
    """Whether a name in a path stands for a port, not an instance."""
    return name.startswith("(")


def _shift(connection: Connection, scope: Design) -> int:
    """From the bits of a copy, at what drives it, to those of the net it copies."""
    assert connection.port_low is not None
    source = scope.copies[connection.instance].source
    return source.part.low + connection.port_low - connection.part.low


def copy_source(scope: Design, driver: Connection, part: Part) -> tuple[Net, Part] | None:
    """What a net copies, if a `Copy` is what drives it."""
    copy = scope.copies.get(driver.instance)
    if copy is None:
        return None
    return scope.nets[copy.source.port], Part(part.low + _shift(driver, scope), part.width)


def sources(scope: Design, net: Net, part: Part) -> list[tuple[Net, Part]]:
    """The nets in the same module that bits of a net are copies of, or the bits themselves."""
    found, left = [], [part]
    for driver in net.drivers:
        if driver.instance in scope.copies and driver.part.overlaps(part):
            common = driver.part.common(part)
            source = copy_source(scope, driver, common)
            assert source is not None
            found += sources(scope, *source)
            left = _without(left, common)
    return found + [(net, p) for p in left]


def _without(parts: list[Part], gone: Part) -> list[Part]:
    result = []
    for part in parts:
        if not part.overlaps(gone):
            result.append(part)
            continue
        if part.low < gone.low:
            result.append(Part(part.low, gone.low - part.low))
        if gone.end < part.end:
            result.append(Part(gone.end, part.end - gone.end))
    return result


def readers(scope: Design, net: Net, part: Part, shift: int = 0,
            copy: str | None = None) -> list[Reader]:
    """Everything in a module that reads some bits of a net."""
    found = []
    for c in net.sinks:
        if not c.part.overlaps(part):
            continue
        common = c.part.common(part)
        if c.instance in scope.copies:
            for copy_net, bits, back in copies_of(scope, c, common):
                found += readers(scope, copy_net, bits, shift + back, copy or c.instance)
            continue
        name = port_name(c.port) if copy and c.instance == PORT else c.instance
        found.append(Reader(name, net, common, shift, c, copy))
    if copy:
        found += [Reader(u.place, net, u.part.common(part), shift, None, copy)
                  for u in net.other_reads if u.part.overlaps(part)]
    return found


def origins(scope: Design, net: Net, part: Part) -> list[Inside]:
    """Bits of a net where a route names them: in the highest module, at the source."""
    found = []
    for source, bits in sources(scope, net, part):
        left = [bits]
        for parent_net, above, here in _outwards(scope, source, bits):
            assert scope.parent is not None
            found += origins(scope.parent, parent_net, above)
            left = _without(left, here)
        found += [Inside(scope, source, p) for p in left]
    return list({(o.scope.path, o.net.name, o.part): o for o in found}.values())


def entries(scope: Design, net: Net, part: Part) -> list[tuple[Design, Connection, Part]]:
    """The connections by which bits of a net enter the wrappers around it, innermost first.

    Each comes with the module that has the connection, and those bits of its net there.
    """
    found = []
    for source, bits in sources(scope, net, part):
        for outer in outer_connections(scope, source):
            assert outer.port_low is not None and scope.parent is not None
            there = Part(outer.port_low, outer.part.width)
            if outer.direction is Direction.IN and there.overlaps(bits):
                here = there.common(bits)
                above = Part(outer.part.low + here.low - there.low, here.width)
                found.append((scope.parent, outer, above))
                found += entries(scope.parent, _holder(scope.parent, outer), above)
    return found


def _holder(scope: Design, connection: Connection) -> Net:
    """The net that has a connection."""
    return next(n for n in scope.nets.values() if any(c is connection for c in n.connections))


def _outwards(scope: Design, net: Net, part: Part) -> list[tuple[Net, Part, Part]]:
    """The nets of the parent module that bits of a net continue to, with both sets of bits."""
    if scope.parent is None:
        return []
    found = []
    for outer in outer_connections(scope, net):
        assert outer.port_low is not None
        there = Part(outer.port_low, outer.part.width)
        if there.overlaps(part):
            here = there.common(part)
            above = Part(outer.part.low + here.low - there.low, here.width)
            found.append((_holder(scope.parent, outer), above, here))
    if found:
        return found
    for reader in readers(scope, net, part):
        if reader.copy and reader.connection and reader.connection.instance == PORT:
            found += [(n, above, Part(here.low + reader.shift, here.width))
                      for n, above, here in _outwards(scope, reader.net, reader.part)]
    return found


def flatten(design: Design) -> Design:
    """The blocks and nets of a module and its opened wrappers, as one module.

    Each net has the name it has where it is highest, and there at its driver. The wrappers
    stay in `instances`, but a net connects to one only if it cannot be followed inside.
    """
    nets: dict[str, Net] = {}
    for scope in design.scopes():
        for net in scope.nets.values():
            own = [o.part for o in origins(scope, net, net.whole)
                   if o.net is net and o.scope is scope]
            if own:
                name = scope.qualified(net.name)
                nets[name] = replace(net, name=name, connections=[], other_reads=[],
                                     other_drivers=[])
                for part in own:
                    _collect(nets[name], scope, net, part, 0)
    scopes = list(design.scopes())
    return replace(
        design,
        nets=nets,
        instances={name: i for scope in scopes for name, i in scope.instances.items()},
        modules={name: m for scope in scopes for name, m in scope.modules.items()},
        generated=[text for scope in scopes for text in scope.generated],
        copies={},
        wrappers={},
    )


def _collect(flat: Net, scope: Design, net: Net, window: Part, shift: int,
             entered: str = "", copy: bool = False) -> None:
    """Add what uses the bits `window` of a net to the flattened net.

    `entered` is "in" or "out" if they were followed into the wrapper through a port with that
    direction. `copy` is whether they were followed through an `assign`.
    """
    def shifted(part: Part) -> Part:
        found = part.common(window)
        return Part(found.low + shift, found.width)

    for c in net.connections:
        if not c.part.overlaps(window):
            continue
        part = c.part.common(window)
        if c.instance in scope.copies:
            if c.direction is Direction.IN:
                for copy_net, bits, back in copies_of(scope, c, part):
                    _collect(flat, scope, copy_net, bits, shift + back, entered, copy=True)
            continue
        # A net that crosses a wrapper through an `assign` ends there, and another starts.
        crosses = copy and entered == "in" and c.direction is Direction.IN
        if entered and c.instance == PORT and not crosses:
            continue
        found = inside(scope, c, part)
        drivers: list[tuple[Net, Part]] = []
        if found and c.direction is Direction.OUT:
            drivers = sources(found.scope, found.net, found.part)
        # An output that logic in the wrapper drives has no block to follow it to.
        stuck = any(u.part.overlaps(p) for n, p in drivers for u in n.other_drivers) or any(
            d.instance == PORT and n is not found.net and d.part.overlaps(p)
            for n, p in drivers for d in n.drivers if found)
        if found is None or stuck:
            values = {f.name: getattr(c, f.name) for f in fields(Connection)}
            values["part"] = shifted(c.part)
            if c.instance == PORT and scope.path:
                values["instance"] = scope.path
            flat.connections.append(
                FlatConnection(**values, scope=scope, source=c, shift=shift))
        if found is None:
            continue
        to_flat = part.low + shift - found.part.low
        if c.direction is not Direction.OUT:
            _collect(flat, found.scope, found.net, found.part, to_flat, "in")
            continue
        for n, p in drivers:
            if any(d.instance == PORT and d.part.overlaps(p) for d in n.drivers):
                continue  # it is a net of its own, from an input of the wrapper
            _collect(flat, found.scope, n, p, to_flat + _distance(found, n, p), "out")
    flat.other_reads += [Use(u.place, shifted(u.part)) for u in net.other_reads
                         if u.part.overlaps(window)]
    if not entered or copy:
        flat.other_drivers += [Use(u.place, shifted(u.part)) for u in net.other_drivers
                               if u.part.overlaps(window)]


def copies_of(scope: Design, source: Connection, part: Part) -> list[tuple[Net, Part, int]]:
    """The nets that copy some bits, which bits of them, and the shift back to the original."""
    found = []
    for name, target in scope.copies[source.instance].targets:
        assert target.port_low is not None
        there = Part(source.part.low + target.port_low, target.width)
        if there.overlaps(part):
            bits, back = there.common(part), _shift(target, scope)
            found.append((scope.nets[name], Part(bits.low - back, bits.width), back))
    return found


def _distance(port: Inside, net: Net, part: Part) -> int:
    """From the bits of a net to those of the output port that copies it."""
    if net is port.net:
        return 0
    return next(-r.shift for r in readers(port.scope, net, part)
                if r.connection and r.connection.instance == PORT and r.net is port.net
                and r.part.overlaps(port.part))
