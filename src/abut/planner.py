"""Plan feedthroughs: turn the requested routes into ports, nets and reconnections.

The planner only reads the design and the routes and returns a Plan. It does
not edit any source; the rewriter applies the plan. Keeping the two apart
lets a plan be reported, checked or serialized before anything is written.
"""

from dataclasses import dataclass, field

from .errors import AbutError
from .model import Design, Direction, Net
from .routes import Group, ModuleChoice, Route, RouteSpec


@dataclass(frozen=True)
class Feedthrough:
    """A net passing through one block, from an input port to an output port."""

    net: str  # the original net in the top module
    instance: str  # the block it passes through
    module: str  # the module it is in, which is the instance's layout
    name: str
    width: int
    in_port: str
    out_port: str
    in_net: str  # top-level net driving in_port
    out_net: str  # top-level net driven by out_port (a new net)
    registers: int = 0  # between in_port and out_port; none means a plain wire


@dataclass
class Layout:
    """A module that some instances share, so they are placed and routed once.

    If `name` is not `module`, it is a copy of `module`.
    """

    name: str
    module: str
    instances: list[str]
    clock: str | None = None  # the port that clocks its registers
    feedthroughs: dict[str, int] = field(default_factory=dict)  # name -> width
    registers: dict[str, int] = field(default_factory=dict)  # feedthrough name -> how many

    @property
    def is_copy(self) -> bool:
        return self.name != self.module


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
    latency: dict[str, int]  # sink instance -> clock cycles added by registers
    not_rerouted: list[str]  # where else the original net is still read, as `file:line`


@dataclass
class Plan:
    routes: list[NetRoute] = field(default_factory=list)
    layouts: list[Layout] = field(default_factory=list)
    feedthroughs: list[Feedthrough] = field(default_factory=list)
    reconnects: list[Reconnect] = field(default_factory=list)
    new_nets: dict[str, int] = field(default_factory=dict)  # name -> width

    def layout_of(self, instance: str) -> Layout | None:
        return next((x for x in self.layouts if instance in x.instances), None)

    def unused(self, layout: Layout) -> dict[str, list[str]]:
        """The feedthroughs each instance of a layout has but does not use."""
        used = {(ft.instance, ft.name) for ft in self.feedthroughs}
        unused = {i: [n for n in layout.feedthroughs if (i, n) not in used]
                  for i in layout.instances}
        return {i: names for i, names in unused.items() if names}


def feedthrough_ports(name: str) -> tuple[str, str]:
    return f"ft_{name}_in", f"ft_{name}_out"


def feedthrough_net(net: str, instance: str) -> str:
    return f"{net}__ft_{instance}"


def plan_feedthroughs(design: Design, spec: RouteSpec) -> Plan:
    if spec.top != design.top:
        raise AbutError(f"the routes are for top `{spec.top}`, design top is `{design.top}`")
    by_net: dict[str, list[Route]] = {}
    for route in spec.routes:
        by_net.setdefault(route.net, []).append(route)

    plan = Plan(layouts=_layouts(design, spec.modules))
    for name in sorted(by_net):
        if name not in design.nets:
            raise AbutError(f"net `{name}` is not in the top module")
        net = design.nets[name]
        reason = unroutable_reason(net)
        if reason:
            raise AbutError(f"net `{name}` cannot be routed: it {reason}")
        _route_net(design, net, by_net[name], plan)
    for nets in spec.aligned:
        _check_aligned(design, nets, plan)
    for layout in plan.layouts:
        _check_in_place(design, layout)
    return plan


def _layouts(design: Design, choices: list[ModuleChoice]) -> list[Layout]:
    """The layouts of every module that has one instance or a [[module]] entry."""
    instances: dict[str, list[str]] = {}
    for inst in design.instances.values():
        instances.setdefault(inst.module, []).append(inst.name)

    layouts = []
    for choice in choices:
        name = choice.name
        if name not in instances:
            raise AbutError(f"module `{name}` has no instances in the top module")
        if choice.clock and choice.clock not in design.modules[name].port_names:
            raise AbutError(f"module `{name}` has no port `{choice.clock}` to use as its clock")
        if choice.layout is None and choice.groups is None:
            continue  # it only names the clock
        if choice.layout == "shared":
            groups = [Group(name, instances[name])]
        elif choice.layout == "unique":
            groups = [Group(f"{name}__{i}", [i]) for i in instances[name]]
        else:
            groups = choice.groups
            _check_groups(name, groups, instances[name])
        for group in groups:
            if group.name != name and group.name in design.definitions:
                raise AbutError(f"module `{name}`: there is already a module `{group.name}`")
            if group.name in [x.name for x in layouts]:
                raise AbutError(f"module `{name}`: there is already a group `{group.name}`")
            parameters = {design.instances[i].parameters for i in group.instances}
            if len(parameters) > 1:
                raise AbutError(
                    f"module `{name}`: {', '.join(group.instances)} cannot share a layout, "
                    "because their parameters differ; put them in different groups"
                )
            layouts.append(Layout(group.name, name, list(group.instances), choice.clock))

    chosen = {layout.module for layout in layouts}
    clocks = {choice.name: choice.clock for choice in choices}
    for name, of_module in instances.items():
        if name not in chosen and design.modules[name].instance_count == 1:
            layouts.append(Layout(name, name, of_module, clocks.get(name)))
    return layouts


def _check_groups(module: str, groups: list[Group], instances: list[str]) -> None:
    seen: set[str] = set()
    for group in groups:
        for name in group.instances:
            if name not in instances:
                raise AbutError(
                    f"module `{module}`: group `{group.name}` lists {name}, which is not an "
                    "instance of it in the top module"
                )
            if name in seen:
                raise AbutError(f"module `{module}`: {name} is in more than one group")
            seen.add(name)
    missing = [i for i in instances if i not in seen]
    if missing:
        raise AbutError(f"module `{module}`: {', '.join(missing)} is not in any group")


def _check_aligned(design: Design, nets: list[str], plan: Plan) -> None:
    """Nets that belong together must reach an instance that reads them at the same time."""
    latency = {route.net: route.latency for route in plan.routes}
    arrivals: dict[str, dict[str, int]] = {}  # instance -> net -> cycles
    for name in nets:
        if name not in design.nets:
            raise AbutError(f"[[aligned]]: net `{name}` is not in the top module")
        for sink in design.nets[name].sinks:
            cycles = latency.get(name, {}).get(sink.instance, 0)
            arrivals.setdefault(sink.instance, {})[name] = cycles
    together = [a for a in arrivals.values() if len(a) > 1]
    for name in nets:
        if not any(name in a for a in together):
            raise AbutError(
                f"[[aligned]]: no instance reads `{name}` together with another of "
                f"{', '.join(nets)}, so there is nothing to compare it with"
            )
    for instance, cycles in arrivals.items():
        if len(set(cycles.values())) > 1:
            found = ", ".join(f"`{n}` after {c}" for n, c in cycles.items())
            raise AbutError(
                f"[[aligned]]: nets reach {instance} with different numbers of added cycles: "
                f"{found}"
            )


def _check_in_place(design: Design, layout: Layout) -> None:
    """Editing a module changes all its instances, so abut must know all of them."""
    if layout.is_copy or not layout.feedthroughs:
        return
    known = sum(i.module == layout.module for i in design.instances.values())
    others = design.modules[layout.module].instance_count - known
    if others:
        raise AbutError(
            f"module `{layout.module}` has {others} more instance(s) that are not directly in "
            "the top module, and adding feedthroughs would change those too; use `groups` with "
            "names other than the module's, so that abut makes copies"
        )


def unroutable_reason(net: Net) -> str | None:
    """Why a net cannot take a feedthrough, or None if it can."""
    if any(c.direction is Direction.INOUT for c in net.connections):
        return "has inout connections (not supported yet)"
    if net.is_top_port:
        return "connects to a top-level port (not supported yet)"
    if net.type_problem:
        return net.type_problem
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
            ports = feedthrough_ports(route.feedthrough_in(name))
            clash = set(ports) & _ports_of(design, name)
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

    # What each block's feedthrough is called, and its registers. Routes that share a
    # block must agree.
    names: dict[str, str] = {}
    registers: dict[str, int] = {}
    for route in routes:
        for node in route.via:
            name = route.feedthrough_in(node)
            if names.setdefault(node, name) != name:
                raise AbutError(
                    f"net `{net.name}`: its routes use both feedthrough `{names[node]}` and "
                    f"`{name}` in {node}"
                )
            count = route.registers_in(node)
            if registers.setdefault(node, count) != count:
                raise AbutError(
                    f"net `{net.name}`: its routes ask for both {registers[node]} and {count} "
                    f"register(s) in {node}"
                )

    latency = {sink: sum(registers[n] for n in path[1:-1]) for sink, path in paths.items()}
    plan.routes.append(NetRoute(net.name, driver, paths, latency, net.other_reads))

    clocks: dict[str, str] = {}  # clock net -> a block with registers that uses it
    for node in sorted(interior):
        up = parent[node]
        module = design.modules[design.instances[node].module]
        layout = plan.layout_of(node)
        if layout is None:
            raise AbutError(
                f"net `{net.name}` needs a feedthrough in {node}, but module `{module.name}` has "
                f"{module.instance_count} instances. Add a [[module]] entry for it to the routes "
                'file with `layout = "shared"` to give all of them the feedthrough, "unique" to '
                "give each its own copy of the module, or `groups`"
            )
        name = names[node]
        other = next((f for f in plan.feedthroughs if (f.instance, f.name) == (node, name)), None)
        if other:
            raise AbutError(
                f"nets `{other.net}` and `{net.name}` both use feedthrough `{name}` in {node}"
            )
        if layout.feedthroughs.setdefault(name, net.width) != net.width:
            raise AbutError(
                f"net `{net.name}` has {net.width} bit(s), but feedthrough `{name}` of module "
                f"`{layout.name}` has {layout.feedthroughs[name]}"
            )
        if layout.registers.setdefault(name, registers[node]) != registers[node]:
            raise AbutError(
                f"net `{net.name}` needs {registers[node]} register(s) in {node}, but "
                f"feedthrough `{name}` of module `{layout.name}` has {layout.registers[name]}"
            )
        if registers[node]:
            clocks.setdefault(_clock_net(design, net, node, layout), node)
            if len(clocks) > 1:
                (net1, block1), (net2, block2) = clocks.items()
                raise AbutError(
                    f"net `{net.name}` has registers on different clocks: `{net1}` in {block1} "
                    f"and `{net2}` in {block2}"
                )
        in_port, out_port = feedthrough_ports(name)
        if signal[node] in design.nets:
            raise AbutError(f"net name `{signal[node]}` already exists in the top module")
        plan.feedthroughs.append(
            Feedthrough(
                net=net.name,
                instance=node,
                module=layout.name,
                name=name,
                width=net.width,
                in_port=in_port,
                out_port=out_port,
                in_net=signal[up],
                out_net=signal[node],
                registers=registers[node],
            )
        )
        plan.new_nets[signal[node]] = net.width

    for sink in net.sinks:
        if sink.instance not in parent:
            continue
        new = signal[parent[sink.instance]]
        if new != net.name:
            plan.reconnects.append(Reconnect(sink.instance, sink.port, net.name, new))


def _clock_net(design: Design, net: Net, instance: str, layout: Layout) -> str:
    """The top-level net that clocks the registers in an instance."""
    module = layout.module
    if layout.clock is None:
        raise AbutError(
            f"net `{net.name}` needs a register in {instance}, but the routes file does not "
            f"name a clock. Add `clock = \"<port>\"` to a [[module]] entry for `{module}`"
        )
    for candidate in design.nets.values():
        for c in candidate.connections:
            if (c.instance, c.port) == (instance, layout.clock):
                if c.direction is not Direction.IN or c.width != 1:
                    raise AbutError(
                        f"port `{layout.clock}` of module `{module}` cannot be a clock: it is "
                        f"not a one-bit input"
                    )
                return candidate.name
    raise AbutError(
        f"net `{net.name}` needs a register in {instance}, but its clock port "
        f"`{layout.clock}` is not connected to a net"
    )
