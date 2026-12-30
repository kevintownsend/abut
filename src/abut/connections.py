"""List the connections between blocks, to compare with a floorplan.

A net with several sinks is several connections, because each sink may or may
not be next to the driver.
"""

from collections.abc import Iterator
from dataclasses import dataclass

from .hierarchy import FlatConnection, entries, flatten, origins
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


Pair = tuple[Signal, Connection, Connection]  # what is connected, its driver and its sink


@dataclass(frozen=True)
class Alias:
    """Another name for a net that is listed."""

    listed: Signal
    other: Signal
    driver: str


def block_connections(design: Design, plan: Plan | None = None,
                      ports: bool = False) -> list[BlockConnection]:
    """Every pair of blocks where one drives a net that the other reads.

    With `ports`, the top module's own ports count as a block. An opened wrapper does not:
    the blocks inside it do. A net with several names is listed under one of them. The result
    is sorted by blocks, so that connections between the same two are together.
    """
    design = flatten(design)
    found = set()
    for signal, driver, sink in _named_once(design, ports)[0]:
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
    pairs, aliases = _named_once(design, ports)
    for signal, _, sink in pairs:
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
            noted.update((name, place) for place in signal.other_reads
                         for name in [signal.net.name, *(a.other.net.name for a in aliases
                                                         if a.listed.net is signal.net)])

    result += _alias_notes(aliases)
    result += _wide_entries(design, pairs)
    for net in design.nets.values():
        for driver in net.drivers:
            if driver.instance == PORT and not ports:
                continue
            driven = signal_of(net, driver.part)
            assert driven is not None  # what a port connects to is written as a single select
            places = [p for p in driven.other_reads if (net.name, p) not in noted]
            if places:
                known = any(u.place in places and not u.missing for u in net.other_reads)
                result.append(
                    f"{driven} from {driver.instance} goes to "
                    f"{'logic or a generate block at ' if known else ''}{', '.join(places)}; "
                    "blocks it reaches from there are not listed"
                )
        joined = _joined_by_inouts(
            [c for c in net.connections if ports or c.instance != PORT])
        if joined:
            result.append(f"{net.name} joins {', '.join(joined)} through inout ports; "
                          "this is not listed")
    if design.generated:
        result.append("blocks in generate blocks are not listed, nor are their connections: "
                      + ", ".join(design.generated))
    if design.missing:
        result.append("blocks without source are not listed, nor are their connections: "
                      + ", ".join(f"{name} ({m})" for name, m in design.missing.items()))
    return list(dict.fromkeys(result))


def _unflattened(connection: Connection) -> tuple[Net, Connection]:
    """A connection of a flattened net as it is in its module, with its net there."""
    assert isinstance(connection, FlatConnection)
    return connection.scope.holder(connection.source), connection.source


def _wide_entries(design: Design, pairs: list[Pair]) -> list[str]:
    """Ports of opened wrappers that take more bits than a block inside reads.

    A route for only those bits can go through blocks inside the wrapper, but outside it the
    connection to the port has to be split. This finds those that cannot be.
    """
    found: dict[tuple[str, str], str] = {}  # one for each port, however many parts it has
    for signal, _, sink in pairs:
        if unroutable_reason(signal) or not signal.part.overlaps(sink.part):
            continue
        bits = signal.part.common(sink.part)
        inner, _ = _unflattened(sink)
        assert isinstance(sink, FlatConnection)
        for scope, outer, part in entries(
                sink.scope, inner, Part(bits.low - sink.shift, bits.width)):
            if part.covers(outer.part) or (outer.instance, outer.port) in found:
                continue
            net = scope.holder(outer)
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


def _alias_notes(aliases: list[Alias]) -> list[str]:
    """One note for each two names of a net, however many parts of it have both."""
    found: dict[tuple[str, str, str], list[Alias]] = {}
    for alias in aliases:
        found.setdefault((alias.listed.net.name, alias.other.net.name, alias.driver),
                         []).append(alias)
    result = []
    for (listed, other, driver), same in found.items():
        names = {(str(a.listed), str(a.other)) for a in same}
        if len(names) == 1:
            text = f"{same[0].listed} from {driver} is also called {same[0].other}"
        else:
            text = f"parts of {listed} from {driver} are also in {other}"
        result.append(f"{text}; blocks reached by both names are listed under {listed}, "
                      "and a route to them can use either name")
    return result


def _named_once(design: Design, ports: bool) -> tuple[list[Pair], list[Alias]]:
    """The pairs, without those that are another one under another name of the net.

    A net gets two names if it leaves a wrapper by two ports. The blocks inside that read it
    are then sinks of both nets. Of the two, this keeps the name with more of the driver's
    bits, or else the one that more blocks read.
    """
    pairs = list(_pairs(design, ports))
    def bits(pair: Pair) -> Part:
        """What the sink reads from the driver, as bits of the net in the sink's module."""
        _, driver, sink = pair
        assert isinstance(sink, FlatConnection)
        common = driver.part.common(sink.part)
        return Part(common.low - sink.shift, common.width)

    readers: dict[str, set[str]] = {}
    widest: dict[tuple[str, str], int] = {}
    for pair in pairs:
        signal, driver, sink = pair
        if sink.instance != PORT:  # so that the choice is the same with and without `ports`
            readers.setdefault(signal.net.name, set()).add(sink.instance)
            key = signal.net.name, driver.instance
            widest[key] = max(widest.get(key, 0), bits(pair).width)

    def rank(i: int) -> tuple[int, int, int]:
        signal, driver, _ = pairs[i]
        return (-bits(pairs[i]).width,  # first of all, as it can cover the others
                -widest.get((signal.net.name, driver.instance), 0),
                -len(readers.get(signal.net.name, ())))

    kept: dict[tuple[int, int], list[int]] = {}
    aliases = {}
    for i in sorted(range(len(pairs)), key=rank):
        signal, driver, sink = pairs[i]
        assert isinstance(driver, FlatConnection) and isinstance(sink, FlatConnection)
        same = kept.setdefault((id(driver.source), id(sink.source)), [])
        first = next((k for k in same if bits(pairs[k]).covers(bits(pairs[i]))), None)
        if first is None:
            same.append(i)
            continue
        listed, _, listed_sink = pairs[first]
        assert isinstance(listed_sink, FlatConnection)
        here = bits(pairs[i])
        name = signal_of(listed.net, Part(here.low + listed_sink.shift, here.width)) or listed
        if str(name) != str(signal):
            aliases[i] = Alias(name, signal, driver.instance)
    listed_pairs = sorted(i for same in kept.values() for i in same)
    return [pairs[i] for i in listed_pairs], [aliases[i] for i in sorted(aliases)]


def _pairs(design: Design, ports: bool) -> Iterator[Pair]:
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
