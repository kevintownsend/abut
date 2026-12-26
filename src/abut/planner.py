"""Plan feedthroughs: turn the requested routes into ports, nets and reconnections.

The planner only reads the design and the routes and returns a Plan. It does
not edit any source; the rewriter applies the plan. Keeping the two apart
lets a plan be reported, checked or serialized before anything is written.
"""

import itertools
from dataclasses import dataclass, field

from .errors import AbutError
from .model import PORT, Connection, Design, Direction, Net
from .parts import NetType, Part, identifier, parse_part
from .routes import Group, ModuleChoice, Route, RouteSpec


@dataclass(frozen=True)
class Signal:
    """A net, or a part of one that a single select can name."""

    net: Net
    part: Part
    select: str  # empty for a whole net
    type: NetType

    def __str__(self) -> str:
        return f"{self.net.name}{self.select}"

    @property
    def drivers(self) -> list[Connection]:
        return [c for c in self.net.drivers if c.part.overlaps(self.part)]

    @property
    def sinks(self) -> list[Connection]:
        """The connections that read any of its bits."""
        return [c for c in self.net.sinks if c.part.overlaps(self.part)]

    @property
    def other_reads(self) -> list[str]:
        places = [u.place for u in self.net.other_reads if u.part.overlaps(self.part)]
        return list(dict.fromkeys(places))

    @property
    def other_drivers(self) -> list[str]:
        places = [u.place for u in self.net.other_drivers if u.part.overlaps(self.part)]
        return list(dict.fromkeys(places))


def signal_of(net: Net, part: Part) -> Signal | None:
    """None if no single select has these bits."""
    found = net.type.describe(part)
    return Signal(net, part, *found) if found else None


def find_signal(design: Design, text: str) -> Signal:
    """The net or part that the routes file calls `text`."""
    net, part = design.nets.get(text), None
    if net is not None:
        part = net.whole
    elif parsed := parse_part(text):
        name, steps = parsed
        net = design.nets.get(name)
        if net is None:
            raise AbutError(f"net `{name}` is not in the top module")
        part = net.type.locate(steps)
    signal = signal_of(net, part) if net and part else None
    if signal is None:
        known = f"net `{net.name}` has no such part" if net else "it is not in the top module"
        raise AbutError(f"net `{text}`: {known}")
    return signal


@dataclass(frozen=True)
class Feedthrough:
    """A net passing through one block, from an input port to an output port.

    If the block also reads the net, the input is its own port for it.
    """

    net: str  # the original net in the top module, or the part of it that passes through
    source: str  # the original net's name
    part: Part  # the bits of it
    instance: str  # the block it passes through
    module: str  # the module it is in, which is the instance's layout
    name: str
    width: int
    in_port: str
    out_port: str
    in_net: str  # top-level net driving in_port, or the part of it
    out_net: str  # top-level net driven by out_port (a new net), or the part of it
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
    # Feedthrough name -> the module's own port that it continues, or None if it gets a new one.
    own_ports: dict[str, str | None] = field(default_factory=dict)

    @property
    def is_copy(self) -> bool:
        return self.name != self.module


@dataclass(frozen=True)
class Reconnect:
    """A connection that moves to another net.

    Most are sinks that move from the original net to a feedthrough's output. If a route
    goes to an output port of the top module, the last feedthrough drives the port, so the
    driver moves to a new net, and so do the sinks that stay directly connected to it. The
    port itself has one of these for each part that is routed to it, but does not move.
    """

    connection: Connection
    part: Part  # the bits of the net that move
    new_net: str
    via: tuple[str, ...]  # the blocks on the way from the driver
    cycles: int  # added by their registers


@dataclass
class NetRoute:
    net: str  # or the part of it that is routed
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
    new_nets: dict[str, str] = field(default_factory=dict)  # name -> the net it copies
    warnings: list[str] = field(default_factory=list)

    def layout_of(self, instance: str) -> Layout | None:
        return next((x for x in self.layouts if instance in x.instances), None)

    def reconnect_of(self, connection: Connection, part: Part) -> Reconnect | None:
        return next((r for r in self.reconnects
                     if r.connection is connection and r.part.covers(part)), None)

    def cycles_to(self, connection: Connection, part: Part) -> dict[Part, int]:
        """The clock cycles that registers add on the way to some bits of a sink's connection.

        Only an output port of the top module can have parts that differ.
        """
        found = {r.part.common(part): r.cycles for r in self.reconnects
                 if r.connection is connection and r.part.overlaps(part)}
        at = part.low
        for routed in sorted(found, key=lambda p: p.low):
            if routed.low > at:
                found[Part(at, routed.low - at)] = 0
            at = routed.end
        if at < part.end:
            found[Part(at, part.end - at)] = 0
        return found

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
    signals: dict[tuple[str, Part], Signal] = {}
    by_signal: dict[tuple[str, Part], list[Route]] = {}
    for route in spec.routes:
        signal = find_signal(design, route.net)
        key = signal.net.name, signal.part
        signals[key] = signal
        by_signal.setdefault(key, []).append(route)

    plan = Plan(layouts=_layouts(design, spec.modules))
    for key in sorted(signals, key=lambda k: (k[0], k[1].low, k[1].width)):
        reason = unroutable_reason(signals[key])
        if reason:
            raise AbutError(f"net `{signals[key]}` cannot be routed: it {reason}")
        _route_signal(design, signals[key], by_signal[key], plan)
    _check_overlaps_at_ports(list(signals.values()), plan)
    for nets in spec.aligned:
        _check_aligned(design, nets, plan)
    for layout in plan.layouts:
        _check_in_place(design, layout)
    plan.warnings = _skewed_parts(design, plan)
    return plan


def _check_overlaps_at_ports(signals: list[Signal], plan: Plan) -> None:
    """A route to an output port moves the driver, so other routes cannot start at its old net."""
    at_ports = [s for s in signals for c in s.net.sinks
                if c.instance == PORT and plan.reconnect_of(c, s.part)]
    for a in at_ports:
        for b in signals:
            if a.net is b.net and a.part != b.part and a.part.overlaps(b.part):
                raise AbutError(
                    f"net `{a}` is routed to the top module's port, and `{b}` has some of the "
                    "same bits; name the same bits in both routes"
                )


def _layouts(design: Design, choices: list[ModuleChoice]) -> list[Layout]:
    """The layouts of every module that has one instance or a [[module]] entry."""
    instances: dict[str, list[str]] = {}
    for inst in design.instances.values():
        instances.setdefault(inst.module, []).append(inst.name)

    layouts: list[Layout] = []
    for choice in choices:
        name = choice.name
        if name not in instances:
            raise AbutError(f"module `{name}` has no instances in the top module")
        if choice.clock and choice.clock not in design.modules[name].port_names:
            raise AbutError(f"module `{name}` has no port `{choice.clock}` to use as its clock")
        if choice.layout == "shared":
            groups = [Group(name, instances[name])]
        elif choice.layout == "unique":
            groups = [Group(f"{name}__{i}", [i]) for i in instances[name]]
        elif choice.groups is None:
            continue  # it only names the clock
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


def _check_aligned(design: Design, names: list[str], plan: Plan) -> None:
    """Nets that belong together must reach an instance that reads them at the same time."""
    arrivals: dict[str, dict[str, set[int]]] = {}  # instance -> net -> cycles
    for name in names:
        try:
            signal = find_signal(design, name)
        except AbutError as e:
            raise AbutError(f"[[aligned]]: {e}") from e
        for sink in signal.sinks:
            nets = arrivals.setdefault(sink.instance, {})
            cycles = plan.cycles_to(sink, sink.part.common(signal.part))
            nets.setdefault(name, set()).update(cycles.values())
    together = [nets for nets in arrivals.values() if len(nets) > 1]
    for name in names:
        if not any(name in nets for nets in together):
            raise AbutError(
                f"[[aligned]]: nothing reads `{name}` together with another of "
                f"{', '.join(names)}, so there is nothing to compare it with"
            )
    for instance, nets in arrivals.items():
        if len(set.union(*nets.values())) > 1:
            found = ", ".join(
                f"`{n}` after {' and '.join(map(str, sorted(c)))}" for n, c in nets.items()
            )
            raise AbutError(
                f"[[aligned]]: nets reach {_reader(instance)} with different numbers of added "
                f"cycles: {found}"
            )


def _skewed_parts(design: Design, plan: Plan) -> list[str]:
    """Warn about instances that read parts of one net in different cycles."""
    warnings = []
    for net in design.nets.values():
        arrivals: dict[str, dict[str, int]] = {}  # instance -> part -> cycles
        for sink in net.sinks:
            parts = arrivals.setdefault(sink.instance, {})
            for part, cycles in plan.cycles_to(sink, sink.part).items():
                bits = signal_of(net, part) or f"{net.name}, bits {part.low} to {part.end - 1}"
                parts[str(bits)] = cycles
        for instance, parts in arrivals.items():
            if len(set(parts.values())) > 1:
                found = ", ".join(f"{part} after {n}" for part, n in parts.items())
                warnings.append(
                    f"{_reader(instance)} reads parts of `{net.name}` in different cycles: {found}"
                )
    return warnings


def _reader(instance: str) -> str:
    return "the top module's output" if instance == PORT else instance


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


def unroutable_reason(signal: Signal) -> str | None:
    """Why a net or a part of one cannot take a feedthrough, or None if it can."""
    net = signal.net
    if any(c.direction is Direction.INOUT and c.part.overlaps(signal.part)
           for c in net.connections):
        return "has inout connections (not supported yet)"
    if signal.type.problem:
        return signal.type.problem
    if signal.other_drivers:
        return (
            f"is driven at {', '.join(signal.other_drivers)}; only a net driven by one "
            "instance directly in the top module is supported"
        )
    drivers = signal.drivers
    if len(drivers) == 1 and drivers[0].part.covers(signal.part):
        return None
    parts = [signal_of(net, d.part) for d in drivers]
    if not drivers or any(p is None or p.part.covers(signal.part) for p in parts):
        return f"has {len(drivers)} instance drivers (expected 1)"
    found = ", ".join(f"{d.instance} drives `{p}`" for d, p in zip(drivers, parts, strict=True))
    return f"is not driven as a whole by one port ({found}); route those parts instead"


def _paths(design: Design, signal: Signal, routes: list[Route]) -> dict[str, list[str]]:
    """The instances each routed sink's signal passes through, driver and sink included."""
    driver = signal.drivers[0].instance
    sinks = {s.instance for s in signal.sinks} - {driver}
    port = signal.net.name if PORT in sinks else None
    if port and any(port in (route.to or []) for route in routes) and port in design.instances:
        raise AbutError(
            f"net `{signal}`: `to` lists {port}, which is both an output port of the top module "
            "and an instance; rename one of them"
        )
    # A route names the port by its own name.
    wanted = [None if route.to is None else [PORT if n == port else n for n in route.to]
              for route in routes]
    if signal.other_reads and any(to is None or PORT in to for to in wanted) and port:
        raise AbutError(
            f"net `{signal}` cannot be routed to the top module's port: it is also read at "
            f"{', '.join(signal.other_reads)}, which abut cannot move to the driver's side of "
            "the feedthroughs"
        )
    elsewhere = (
        f"is read at {', '.join(signal.other_reads)}, which abut cannot reroute; only port "
        "connections of instances directly in the top module are supported"
    )
    if not sinks:
        why = f": it {elsewhere}" if signal.other_reads else ""
        raise AbutError(f"net `{signal}` has no sinks to route to{why}")
    if signal.other_reads and any(route.to is None for route in routes):
        raise AbutError(
            f"net `{signal}` {elsewhere}. To route only some sinks and leave the "
            f"rest on the original net, list them, e.g. `to = [\"{min(sinks)}\"]`"
        )
    paths: dict[str, list[str]] = {}
    ends: set[str] = set()  # the sinks that a route goes to, not those it passes through

    def add(sink: str, path: list[str]) -> None:
        if paths.setdefault(sink, path) != path:
            raise AbutError(
                f"net `{signal}` reaches {sink} by two paths; its routes must form a tree"
            )

    for route, to in zip(routes, wanted, strict=True):
        for name in route.via:
            if name not in design.instances:
                raise AbutError(f"net `{signal}`: via instance {name} is not in the design")
            if name == driver:
                raise AbutError(f"net `{signal}`: via instance {name} is the net's driver")
            ports = feedthrough_ports(_feedthrough_name(signal, route, name))
            clash = set(ports) & _ports_of(design, name)
            if clash:
                raise AbutError(
                    f"net `{signal}`: {name} already has port(s) {', '.join(sorted(clash))}; "
                    "has this design already been routed?"
                )
        # A block that reads the net gets it where the route arrives, and passes it on.
        for i, name in enumerate(route.via):
            if name in sinks:
                add(name, [driver, *route.via[:i], name])
        beyond = [s for s in (sorted(sinks) if to is None else to) if s not in route.via]
        if not beyond:
            raise AbutError(
                f"net `{signal}`: its route goes to nothing beyond {route.via[-1]}; "
                f"leave {route.via[-1]} out of `via`"
            )
        for sink in beyond:
            if sink not in sinks:
                raise AbutError(f"net `{signal}` has no sink on {sink}")
            if sink in ends:
                raise AbutError(f"net `{signal}`: more than one route goes to {sink}")
            ends.add(sink)
            add(sink, [driver, *route.via, sink])
    return paths


def _own_port(signal: Signal, instance: str) -> str | None:
    """The port through which a block reads a signal that it passes on, or None if it does not."""
    ports = [s for s in signal.sinks if s.instance == instance]
    for c in ports:
        # Not a concatenation, nor a net of another width.
        if c.part == signal.part and c.width == c.part.width:
            return c.port
    if ports:
        found = " and ".join(f"the {c.width}-bit port {c.port} reads "
                             f"`{signal_of(signal.net, c.part)}`" for c in ports)
        raise AbutError(
            f"net `{signal}` passes through {instance}, which also reads it. To pass it on, one "
            f"port of {instance} must connect to exactly `{signal}`, but {found}"
        )
    return None


def _feedthrough_name(signal: Signal, route: Route, instance: str) -> str:
    return route.feedthrough_in(instance) or identifier(signal.net.name, signal.select)


def _ports_of(design: Design, instance: str) -> set[str]:
    return design.modules[design.instances[instance].module].port_names


def _route_signal(design: Design, signal: Signal, routes: list[Route], plan: Plan) -> None:
    driver = signal.drivers[0].instance
    paths = _paths(design, signal, routes)

    # Blocks strictly inside a path carry the net through.
    interior = {node for path in paths.values() for node in path[1:-1]}
    own_ports = {node: _own_port(signal, node) for node in sorted(interior)}

    # Merge the paths into a tree rooted at the driver, so that a block shared
    # by several paths gets one feedthrough, not one per sink.
    parent: dict[str, str] = {}
    for path in paths.values():
        for a, b in itertools.pairwise(path):
            if parent.setdefault(b, a) != a:
                raise AbutError(
                    f"net `{signal}` reaches {b} from both {parent[b]} and {a}; its routes "
                    "must form a tree"
                )

    # The signal leaving each block on the tree is the original net for the driver
    # and a new net for each feedthrough.
    net = signal.net
    leaving = {driver: net.name} | {n: feedthrough_net(net.name, n) for n in interior}
    if PORT in paths:
        # The port keeps its name, so the last block before it drives the original net, and
        # the driver a new one.
        leaving[driver] = feedthrough_net(net.name, driver)
        leaving[parent[PORT]] = net.name
    for name in leaving.values():
        if name != net.name:
            if name in design.nets:
                raise AbutError(f"net name `{name}` already exists in the top module")
            plan.new_nets[name] = net.name

    # What each block's feedthrough is called, and its registers. Routes that share a
    # block must agree.
    names: dict[str, str] = {}
    registers: dict[str, int] = {}
    for route in routes:
        for node in route.via:
            name = _feedthrough_name(signal, route, node)
            if names.setdefault(node, name) != name:
                raise AbutError(
                    f"net `{signal}`: its routes use both feedthrough `{names[node]}` and "
                    f"`{name}` in {node}"
                )
            count = route.registers_in(node)
            if registers.setdefault(node, count) != count:
                raise AbutError(
                    f"net `{signal}`: its routes ask for both {registers[node]} and {count} "
                    f"register(s) in {node}"
                )

    latency = {sink: sum(registers[n] for n in path[1:-1]) for sink, path in paths.items()}
    plan.routes.append(NetRoute(str(signal), driver, paths, latency, signal.other_reads))

    clocks: dict[str, str] = {}  # clock net -> a block with registers that uses it
    for node in sorted(interior):
        up = parent[node]
        module = design.modules[design.instances[node].module]
        layout = plan.layout_of(node)
        if layout is None:
            raise AbutError(
                f"net `{signal}` needs a feedthrough in {node}, but module `{module.name}` has "
                f"{module.instance_count} instances. Add a [[module]] entry for it to the routes "
                'file with `layout = "shared"` to give all of them the feedthrough, "unique" to '
                "give each its own copy of the module, or `groups`"
            )
        name = names[node]
        other = next((f for f in plan.feedthroughs if (f.instance, f.name) == (node, name)), None)
        if other:
            raise AbutError(
                f"nets `{other.net}` and `{signal}` both use feedthrough `{name}` in {node}"
            )
        if layout.feedthroughs.setdefault(name, signal.part.width) != signal.part.width:
            raise AbutError(
                f"net `{signal}` has {signal.part.width} bit(s), but feedthrough `{name}` of "
                f"module `{layout.name}` has {layout.feedthroughs[name]}"
            )
        if layout.registers.setdefault(name, registers[node]) != registers[node]:
            raise AbutError(
                f"net `{signal}` needs {registers[node]} register(s) in {node}, but "
                f"feedthrough `{name}` of module `{layout.name}` has {layout.registers[name]}"
            )
        if layout.own_ports.setdefault(name, own_ports[node]) != own_ports[node]:
            raise AbutError(
                f"net `{signal}`: feedthrough `{name}` of module `{layout.name}` cannot continue "
                f"{_described(own_ports[node])} in {node} and "
                f"{_described(layout.own_ports[name])} in another instance; give them different "
                "`feedthrough` names"
            )
        if registers[node]:
            clocks.setdefault(_clock_net(design, signal, node, layout), node)
            if len(clocks) > 1:
                (net1, block1), (net2, block2) = clocks.items()
                raise AbutError(
                    f"net `{signal}` has registers on different clocks: `{net1}` in {block1} "
                    f"and `{net2}` in {block2}"
                )
        in_port, out_port = feedthrough_ports(name)
        in_port = own_ports[node] or in_port
        for ft in plan.feedthroughs:
            if ft.instance == node and ft.source == net.name and ft.part.overlaps(signal.part):
                raise AbutError(
                    f"nets `{ft.net}` and `{signal}` both take some of the same bits through "
                    f"{node}; use one route for them, with every sink in its `to`"
                )
        plan.feedthroughs.append(
            Feedthrough(
                net=str(signal),
                source=net.name,
                part=signal.part,
                instance=node,
                module=layout.name,
                name=name,
                width=signal.part.width,
                in_port=in_port,
                out_port=out_port,
                in_net=leaving[up] + signal.select,
                out_net=leaving[node] + signal.select,
                registers=registers[node],
            )
        )

    if PORT in paths:
        _move_driver(signal, paths, leaving[driver], plan)
    for sink in signal.sinks:
        sink_path = paths.get(sink.instance)
        if sink_path is None:
            continue
        port = f"{sink.instance}.{sink.port}"
        if sink.instance != PORT and not signal.part.covers(sink.part):
            raise AbutError(
                f"net `{signal}`: {port} also reads other bits, as "
                f"`{signal_of(net, sink.part)}`; route all of them, or list the other sinks in `to`"
            )
        part = sink.part.common(signal.part)
        if plan.reconnect_of(sink, part):
            raise AbutError(f"net `{signal}`: another route already goes to {port}")
        plan.reconnects.append(
            Reconnect(sink, part, leaving[sink_path[-2]], tuple(sink_path[1:-1]),
                      latency[sink.instance])
        )


def _described(own_port: str | None) -> str:
    return f"the module's own port `{own_port}`" if own_port else "a new input"


def _move_driver(signal: Signal, paths: dict[str, list[str]], new_net: str, plan: Plan) -> None:
    """Move the driver of an output port, and the sinks without a route, to a new net."""
    (driver,) = signal.drivers
    staying = [s for s in signal.sinks if s.instance not in paths]
    for connection in [driver, *staying]:
        if not signal.part.covers(connection.part):
            raise AbutError(
                f"net `{signal}`: {connection.instance}.{connection.port} also connects to other "
                f"bits, as `{signal_of(signal.net, connection.part)}`. A route to the top "
                "module's port moves this connection to another net, so it must have all of "
                "its bits"
            )
        plan.reconnects.append(Reconnect(connection, connection.part, new_net, (), 0))


def _clock_net(design: Design, signal: Signal, instance: str, layout: Layout) -> str:
    """The top-level net, or the bit of one, that clocks the registers in an instance."""
    module = layout.module
    if layout.clock is None:
        raise AbutError(
            f"net `{signal}` needs a register in {instance}, but the routes file does not "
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
                return str(signal_of(candidate, c.part))
    raise AbutError(
        f"net `{signal}` needs a register in {instance}, but its clock port "
        f"`{layout.clock}` is not connected to a net"
    )
