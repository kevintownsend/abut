"""List the connections between blocks, to compare with a floorplan.

A net with several sinks is several connections, because each sink may or may
not be next to the driver.
"""

from collections.abc import Iterator
from dataclasses import dataclass

from .hierarchy import FlatConnection, entries, flatten, holder, origins
from .model import PORT, Connection, Design, Direction, Net
from .parts import Part
from .planner import Plan, Signal, signal_of, split_problem, unroutable_reason


@dataclass(frozen=True)
class BlockConnection:
    net: str  # or the part of it that the sink reads
    width: int
    driver: str
    sink: str
    via: tuple[str, ...]  # the blocks its route passes through, if it has one


def block_connections(design: Design, plan: Plan | None = None,
                      ports: bool = False) -> list[BlockConnection]:
    """Every pair of blocks where one drives a net that the other reads.

    With `ports`, the top module's own ports count as a block. An opened wrapper does not:
    the blocks inside it do. The result is sorted by blocks, so that connections between the
    same two are together.
    """
    design = flatten(design)
    found = set()
    for signal, driver, sink in _pairs(design, ports):
        part = driver.part.common(sink.part)
        # Different ways for some of the bits are left out, as nothing goes that way in full.
        ways = {j.via for j in plan.journeys_to(sink, part)} if plan else {()}
        found.add(BlockConnection(str(signal), part.width,
                                  driver.instance, sink.instance,
                                  ways.pop() if len(ways) == 1 else ()))
    order = {name: i for i, name in enumerate(design.instances)}
    return sorted(found, key=lambda c: (order.get(c.driver, -1), order.get(c.sink, len(order)),
                                        c.net))


def notes(design: Design, ports: bool = False) -> list[str]:
    """What else the user should know: limits of the listed nets, and what is not listed."""
    design = flatten(design)
    result = []
    noted: set[tuple[str, str]] = set()  # the other reads that a note on a listed net gives
    for signal, _, sink in _pairs(design, ports):
        reason = unroutable_reason(signal)
        if reason:
            result.append(f"{signal} cannot take a feedthrough: it {reason}")
        elif sink.instance != PORT and not signal.part.covers(sink.part) and (
                problem := split_problem(*_unflattened(sink))):
            whole = signal_of(signal.net, sink.part)
            result.append(
                f"{signal} cannot take a feedthrough to {sink.instance}, which reads it as part "
                f"of `{whole}`: abut cannot split that, because it {problem}"
            )
        elif signal.other_reads:
            result.append(f"{signal} is also read at {', '.join(signal.other_reads)}")
            noted.update((signal.net.name, place) for place in signal.other_reads)

    result += _wide_entries(design, ports)
    for net in design.nets.values():
        for driver in net.drivers:
            if driver.instance == PORT and not ports:
                continue
            driven = signal_of(net, driver.part)
            assert driven is not None  # what a port connects to is written as a single select
            places = [p for p in driven.other_reads if (net.name, p) not in noted]
            if places:
                result.append(
                    f"{driven} from {driver.instance} goes to logic or a generate block at "
                    f"{', '.join(places)}; blocks it reaches from there are not listed"
                )
        joined = _joined_by_inouts(
            [c for c in net.connections if ports or c.instance != PORT])
        if joined:
            result.append(f"{net.name} joins {', '.join(joined)} through inout ports; "
                          "this is not listed")
    if design.generated:
        result.append("blocks in generate blocks are not listed, nor are their connections: "
                      + ", ".join(design.generated))
    return list(dict.fromkeys(result))


def _unflattened(connection: Connection) -> tuple[Net, Connection]:
    """A connection of a flattened net as it is in its module, with its net there."""
    assert isinstance(connection, FlatConnection)
    return holder(connection.scope, connection.source), connection.source


def _wide_entries(design: Design, ports: bool) -> list[str]:
    """Ports of opened wrappers that take more bits than a block inside reads.

    A route for only those bits can go through blocks inside the wrapper, but outside it the
    connection to the port has to be split. This finds those that cannot be.
    """
    found: dict[tuple[str, str], str] = {}  # one for each port, however many parts it has
    for signal, _, sink in _pairs(design, ports):
        if unroutable_reason(signal) or not signal.part.overlaps(sink.part):
            continue
        bits = signal.part.common(sink.part)
        inner, _ = _unflattened(sink)
        assert isinstance(sink, FlatConnection)
        for scope, outer, part in entries(
                sink.scope, inner, Part(bits.low - sink.shift, bits.width)):
            if part.covers(outer.part) or (outer.instance, outer.port) in found:
                continue
            net = holder(scope, outer)
            problem = split_problem(net, outer)
            if problem is None:
                continue
            tops = origins(scope, net, outer.part)
            whole = signal_of(tops[0].net, tops[0].part) if len(tops) == 1 else None
            text = (f"{outer.instance}.{outer.port} takes more than {signal}, which "
                    f"{sink.instance} reads, so a route for {signal} alone can only go through "
                    f"blocks inside {outer.instance}; abut cannot split the connection, because it "
                    f"{problem}")
            if whole is not None:
                name = tops[0].scope.qualified(str(whole))
                flat = signal_of(design.nets[tops[0].scope.qualified(tops[0].net.name)],
                                 tops[0].part)
                if flat is not None and not unroutable_reason(flat):
                    text += f"; to go through others, route {name}"
            found[outer.instance, outer.port] = text
    return list(found.values())


def _joined_by_inouts(connections: list[Connection]) -> list[str]:
    """The blocks that share bits of a net where at least one of the two ports is an inout."""
    return list(dict.fromkeys(
        a.instance for a in connections for b in connections
        if a.instance != b.instance and a.part.overlaps(b.part)
        and Direction.INOUT in (a.direction, b.direction)
    ))


def _pairs(design: Design, ports: bool) -> Iterator[tuple[Signal, Connection, Connection]]:
    """Every driver and sink on different blocks, and the bits between them."""
    for net in design.nets.values():
        for driver in net.drivers:
            for sink in net.sinks:
                if PORT in (driver.instance, sink.instance) and not ports:
                    continue
                # Only an `assign` joins two ports of the top module.
                both_ports = driver.instance == PORT and sink.port != driver.port
                if sink.instance == driver.instance and not both_ports:
                    continue
                if not sink.part.overlaps(driver.part):
                    continue
                # Bits that no single select has are listed as the sink reads them.
                signal = signal_of(net, driver.part.common(sink.part)) or signal_of(net, sink.part)
                assert signal is not None  # what a sink reads is written as a single select
                yield signal, driver, sink
