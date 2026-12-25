"""Plan feedthroughs: turn the requested routes into ports, nets and reconnections.

The planner only reads the design and the routes and returns a Plan. It does
not edit any source; the rewriter applies the plan. Keeping the two apart
lets a plan be reported, checked or serialized before anything is written.
"""

from dataclasses import dataclass, field

from .errors import AbutError
from .model import Design, Direction, Net
from .routes import Route, RouteSpec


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
    not_rerouted: list[str]  # where else the original net is still read, as `file:line`


@dataclass
class Plan:
    routes: list[NetRoute] = field(default_factory=list)
    feedthroughs: list[Feedthrough] = field(default_factory=list)
    reconnects: list[Reconnect] = field(default_factory=list)
    new_nets: dict[str, int] = field(default_factory=dict)  # name -> width


def feedthrough_ports(net: str) -> tuple[str, str]:
    return f"ft_{net}_in", f"ft_{net}_out"


def feedthrough_net(net: str, instance: str) -> str:
    return f"{net}__ft_{instance}"


def plan_feedthroughs(design: Design, spec: RouteSpec) -> Plan:
    if spec.top != design.top:
        raise AbutError(f"the routes are for top `{spec.top}`, design top is `{design.top}`")
    by_net: dict[str, list[Route]] = {}
    for route in spec.routes:
        by_net.setdefault(route.net, []).append(route)

    plan = Plan()
    for name in sorted(by_net):
        if name not in design.nets:
            raise AbutError(f"net `{name}` is not in the top module")
        net = design.nets[name]
        reason = unroutable_reason(net)
        if reason:
            raise AbutError(f"net `{name}` cannot be routed: it {reason}")
        _route_net(design, net, by_net[name], plan)
    return plan


def unroutable_reason(net: Net) -> str | None:
    """Why a net cannot take a feedthrough, or None if it can."""
    if any(c.direction is Direction.INOUT for c in net.connections):
        return "has inout connections (not supported yet)"
    if net.is_top_port:
        return "connects to a top-level port (not supported yet)"
    if net.other_drivers:
        return (
            f"is driven at {', '.join(net.other_drivers)}; only a net driven by one "
            "instance directly in the top module is supported"
        )
    if len(net.drivers) != 1:
        return f"has {len(net.drivers)} instance drivers (expected 1)"
    return None


def _paths(design: Design, net: Net, routes: list[Route]) -> dict[str, list[str]]:
    """The instances each routed sink's signal passes through, driver and sink included."""
    driver = net.drivers[0].instance
    sinks = {s.instance for s in net.sinks} - {driver}
    elsewhere = (
        f"is read at {', '.join(net.other_reads)}, which abut cannot reroute; only "
        "instances directly in the top module are supported"
    )
    if not sinks:
        why = f": it {elsewhere}" if net.other_reads else ""
        raise AbutError(f"net `{net.name}` has no sinks to route to{why}")
    if net.other_reads and any(route.to is None for route in routes):
        raise AbutError(
            f"net `{net.name}` {elsewhere}. To route only some sinks and leave the "
            f"rest on the original net, list them, e.g. `to = [\"{min(sinks)}\"]`"
        )
    paths: dict[str, list[str]] = {}
    for route in routes:
        for name in route.via:
            if name not in design.instances:
                raise AbutError(f"net `{net.name}`: via instance {name} is not in the design")
            if name == driver:
                raise AbutError(f"net `{net.name}`: via instance {name} is the net's driver")
            clash = set(feedthrough_ports(net.name)) & _ports_of(design, name)
            if clash:
                raise AbutError(
                    f"net `{net.name}`: {name} already has port(s) {', '.join(sorted(clash))}; "
                    "has this design already been routed?"
                )
        for sink in sorted(sinks) if route.to is None else route.to:
            if sink not in sinks:
                raise AbutError(f"net `{net.name}` has no sink on {sink}")
            if sink in paths:
                raise AbutError(f"net `{net.name}`: more than one route goes to {sink}")
            paths[sink] = [driver, *route.via, sink]
    return paths


def _ports_of(design: Design, instance: str) -> set[str]:
    return design.modules[design.instances[instance].module].port_names


def _route_net(design: Design, net: Net, routes: list[Route], plan: Plan) -> None:
    driver = net.drivers[0].instance
    paths = _paths(design, net, routes)
    plan.routes.append(
        NetRoute(net=net.name, driver=driver, paths=paths, not_rerouted=net.other_reads)
    )

    # Blocks strictly inside a path carry the net through.
    interior = {node for path in paths.values() for node in path[1:-1]}
    reading = interior & {s.instance for s in net.sinks}
    if reading:
        raise AbutError(
            f"net `{net.name}` would pass through {', '.join(sorted(reading))}, which "
            "also reads it; this is not supported yet"
        )

    # Merge the paths into a tree rooted at the driver, so that a block shared
    # by several paths gets one feedthrough, not one per sink.
    parent: dict[str, str] = {}
    for path in paths.values():
        for a, b in zip(path, path[1:]):
            if parent.setdefault(b, a) != a:
                raise AbutError(
                    f"net `{net.name}` reaches {b} from both {parent[b]} and {a}; its routes "
                    "must form a tree"
                )

    # The signal leaving each block on the tree is the original net for the driver
    # and a new net for each feedthrough.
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
