"""Plan feedthroughs: decide which blocks each non-abutting net passes through.

The planner only reads the design and the floorplan and returns a Plan. It
does not edit any source; the rewriter applies the plan. Keeping the two apart
lets a plan be reported, checked or serialized before anything is written.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import networkx as nx

from .errors import AbutError
from .floorplan import Floorplan
from .model import Design, Direction, Net


@dataclass(frozen=True)
class Feedthrough:
    """A net passing through one block: an input port wired straight to an output port."""

    net: str  # the original net in the top module
    instance: str  # the block it passes through
    module: str
    width: int
    in_port: str
    out_port: str
    in_net: str  # top-level net driving in_port
    out_net: str  # top-level net driven by out_port (a new net)


@dataclass(frozen=True)
class Reconnect:
    """A sink whose connection moves from the original net to a feedthrough's output."""

    instance: str
    port: str
    old_net: str
    new_net: str


@dataclass
class NetRoute:
    net: str
    driver: str
    paths: dict[str, list[str]]  # sink instance -> instances from driver to sink


@dataclass
class Plan:
    routes: list[NetRoute] = field(default_factory=list)
    feedthroughs: list[Feedthrough] = field(default_factory=list)
    reconnects: list[Reconnect] = field(default_factory=list)
    new_nets: dict[str, int] = field(default_factory=dict)  # name -> width
    skipped: dict[str, str] = field(default_factory=dict)  # net -> reason

    @property
    def is_empty(self) -> bool:
        return not self.feedthroughs


def feedthrough_ports(net: str) -> tuple[str, str]:
    return f"ft_{net}_in", f"ft_{net}_out"


def feedthrough_net(net: str, instance: str) -> str:
    return f"{net}__ft_{instance}"


def plan_feedthroughs(design: Design, floorplan: Floorplan) -> Plan:
    check_placement(design, floorplan)
    graph = floorplan.adjacency()
    plan = Plan()

    for name in sorted(design.nets):
        net = design.nets[name]
        reason = skip_reason(net)
        if reason:
            plan.skipped[name] = reason
            continue
        if name in floorplan.routes:
            via = floorplan.routes[name].via
        else:
            via = []
        _route_net(design, graph, net, via, plan)

    for name in floorplan.routes:
        if name not in design.nets:
            raise AbutError(f"floorplan routes net `{name}`, which is not in the top module")
    return plan


def check_placement(design: Design, floorplan: Floorplan) -> None:
    if floorplan.top != design.top:
        raise AbutError(f"floorplan is for top `{floorplan.top}`, design top is `{design.top}`")
    unplaced = sorted(set(design.instances) - set(floorplan.placements))
    if unplaced:
        raise AbutError(f"instances not placed in the floorplan: {', '.join(unplaced)}")
    unknown = sorted(set(floorplan.placements) - set(design.instances))
    if unknown:
        raise AbutError(f"floorplan places instances not in the design: {', '.join(unknown)}")


def skip_reason(net: Net) -> str | None:
    """Why a net is left alone, or None if it should be routed."""
    if any(c.direction is Direction.INOUT for c in net.connections):
        return "has inout connections (not supported yet)"
    if net.is_top_port:
        return "connects to a top-level port (top-level pin placement is not modeled yet)"
    if not net.connections:
        return "has no instance connections"
    if len(net.drivers) != 1:
        return f"has {len(net.drivers)} instance drivers (expected 1)"
    return None


def _route_net(design: Design, graph: nx.Graph, net: Net, via: list[str], plan: Plan) -> None:
    driver = net.drivers[0].instance
    paths: dict[str, list[str]] = {}
    for sink in net.sinks:
        if sink.instance == driver:
            continue
        waypoints = [driver, *via, sink.instance]
        path = [driver]
        for a, b in zip(waypoints, waypoints[1:]):
            try:
                path += nx.shortest_path(graph, a, b)[1:]
            except nx.NetworkXNoPath:
                raise AbutError(f"net `{net.name}`: no abutting path from {a} to {b}") from None
        paths[sink.instance] = path
    if not paths:
        return
    plan.routes.append(NetRoute(net=net.name, driver=driver, paths=paths))

    # Merge the paths into a tree rooted at the driver, so that a block shared
    # by several paths gets one feedthrough, not one per sink.
    parent: dict[str, str] = {}
    for path in paths.values():
        for a, b in zip(path, path[1:]):
            parent.setdefault(b, a)

    # Blocks strictly inside a path carry the net through. The signal leaving
    # each block on the tree is the original net for the driver and a new net
    # for each feedthrough.
    interior = {node for path in paths.values() for node in path[1:-1]} - {driver}
    reading = interior & {s.instance for s in net.sinks}
    if reading:
        raise AbutError(
            f"net `{net.name}` would pass through {', '.join(sorted(reading))}, which "
            "also reads it; this is not supported yet"
        )
    signal = {driver: net.name} | {n: feedthrough_net(net.name, n) for n in interior}

    for node in sorted(interior):
        up = parent[node]
        inst = design.instances[node]
        module = design.modules[inst.module]
        if module.instance_count > 1:
            raise AbutError(
                f"net `{net.name}` needs a feedthrough in {node}, but module "
                f"`{module.name}` has {module.instance_count} instances; giving one "
                "instance its own copy of the module (uniquification) is not supported yet"
            )
        in_port, out_port = feedthrough_ports(net.name)
        clash = {in_port, out_port} & module.port_names
        if clash:
            raise AbutError(f"module `{module.name}` already has port(s) {', '.join(sorted(clash))}")
        if signal[node] in design.nets:
            raise AbutError(f"net name `{signal[node]}` already exists in the top module")
        plan.feedthroughs.append(
            Feedthrough(
                net=net.name,
                instance=node,
                module=module.name,
                width=net.width,
                in_port=in_port,
                out_port=out_port,
                in_net=signal[up],
                out_net=signal[node],
            )
        )
        plan.new_nets[signal[node]] = net.width

    for sink in net.sinks:
        if sink.instance not in parent:
            continue
        new = signal[parent[sink.instance]]
        if new != net.name:
            plan.reconnects.append(Reconnect(sink.instance, sink.port, net.name, new))
