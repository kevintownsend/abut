"""List the connections between blocks, to compare with a floorplan.

A net with several sinks is several connections, because each sink may or may
not be next to the driver.
"""

from dataclasses import dataclass

from .model import Design
from .planner import Plan, unroutable_reason


@dataclass(frozen=True)
class BlockConnection:
    net: str
    width: int
    driver: str
    sink: str
    via: tuple[str, ...]  # the blocks its route passes through, if it has one


def block_connections(design: Design, plan: Plan | None = None) -> list[BlockConnection]:
    """Every pair of blocks where one drives a net that the other reads.

    They are sorted by blocks, so that connections between the same two are together.
    """
    paths = {route.net: route.paths for route in plan.routes} if plan else {}
    found = set()
    for net in design.nets.values():
        for driver in net.drivers:
            for sink in net.sinks:
                if sink.instance == driver.instance:
                    continue
                path = paths.get(net.name, {}).get(sink.instance, [])
                found.add(BlockConnection(net.name, net.width, driver.instance, sink.instance,
                                          tuple(path[1:-1])))
    order = {name: i for i, name in enumerate(design.instances)}
    return sorted(found, key=lambda c: (order[c.driver], order[c.sink], c.net))


def notes(design: Design, connections: list[BlockConnection]) -> list[str]:
    """What else the user should know about the listed nets."""
    result = []
    for name in dict.fromkeys(c.net for c in connections):
        net = design.nets[name]
        reason = unroutable_reason(net)
        if reason:
            result.append(f"{name} cannot take a feedthrough: it {reason}")
        elif net.other_reads:
            result.append(f"{name} is also read at {', '.join(net.other_reads)}")
    return result
