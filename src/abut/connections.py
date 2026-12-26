"""List the connections between blocks, to compare with a floorplan.

A net with several sinks is several connections, because each sink may or may
not be next to the driver.
"""

from collections.abc import Iterator
from dataclasses import dataclass

from .model import Connection, Design
from .planner import Plan, Signal, signal_of, unroutable_reason


@dataclass(frozen=True)
class BlockConnection:
    net: str  # or the part of it that the sink reads
    width: int
    driver: str
    sink: str
    via: tuple[str, ...]  # the blocks its route passes through, if it has one


def block_connections(design: Design, plan: Plan | None = None) -> list[BlockConnection]:
    """Every pair of blocks where one drives a net that the other reads.

    They are sorted by blocks, so that connections between the same two are together.
    """
    found = set()
    for signal, driver, sink in _pairs(design):
        reconnect = plan.reconnect_of(sink) if plan else None
        found.add(BlockConnection(str(signal), driver.part.common(sink.part).width,
                                  driver.instance, sink.instance,
                                  reconnect.via if reconnect else ()))
    order = {name: i for i, name in enumerate(design.instances)}
    return sorted(found, key=lambda c: (order[c.driver], order[c.sink], c.net))


def notes(design: Design) -> list[str]:
    """What else the user should know about the listed nets."""
    result = []
    for signal, _, sink in _pairs(design):
        reason = unroutable_reason(signal)
        if reason:
            result.append(f"{signal} cannot take a feedthrough: it {reason}")
        elif not signal.part.covers(sink.part):
            whole = signal_of(signal.net, sink.part)
            result.append(
                f"{signal} cannot take a feedthrough to {sink.instance}, which reads it as part "
                f"of `{whole}`: not all of that has the same driver"
            )
        elif signal.other_reads:
            result.append(f"{signal} is also read at {', '.join(signal.other_reads)}")
    return list(dict.fromkeys(result))


def _pairs(design: Design) -> Iterator[tuple[Signal, Connection, Connection]]:
    """Every driver and sink on different blocks, and the bits between them."""
    for net in design.nets.values():
        for driver in net.drivers:
            for sink in net.sinks:
                if sink.instance == driver.instance or not sink.part.overlaps(driver.part):
                    continue
                # Bits that no single select has are listed as the sink reads them.
                signal = signal_of(net, driver.part.common(sink.part)) or signal_of(net, sink.part)
                assert signal is not None  # what a sink reads is written as a single select
                yield signal, driver, sink
