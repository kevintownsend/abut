"""Plan feedthroughs: turn the requested routes into ports, nets and reconnections.

The planner only reads the design and the routes and returns a Plan. It does
not edit any source; the rewriter applies the plan. Keeping the two apart
lets a plan be reported, checked or serialized before anything is written.
"""

import itertools
from dataclasses import dataclass, field, replace
from typing import NoReturn

from .errors import AbutError
from .hierarchy import FlatConnection, flatten, inside, outer_connections
from .model import NEW_OUTPUT, PORT, Connection, Declaration, Design, Direction, Net, Span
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


def find_signal(design: Design, text: str) -> tuple[Design, Signal]:
    """The net or part that the routes file calls `text`, and the module it is in."""
    scope, rest = design, text
    while "." in rest:
        first, _, others = rest.partition(".")
        path = scope.qualified(first)
        if path not in scope.instances:
            break  # a field of a struct
        if path not in scope.wrappers:
            raise AbutError(f"net `{text}`: {path} is not opened")
        scope, rest = scope.wrappers[path], others
    if scope is design:
        return design, _find_in(design, text)
    try:
        signal = _find_in(scope, rest)
    except AbutError:
        raise AbutError(f"net `{text}`: {scope.path} has no net or part `{rest}`") from None
    if outer_connections(scope, signal.net):
        assert scope.parent is not None
        names = _outer_names(scope, signal.net)
        raise AbutError(
            f"net `{text}` goes through a port of {scope.path}; a route has to use the name it "
            f"has outside, {' or '.join(f'`{n}`' for n in names)}"
        )
    return scope, signal


def _outer_names(scope: Design, net: Net) -> list[str]:
    """What a net is called where it is highest."""
    outer = outer_connections(scope, net)
    if not outer or scope.parent is None:
        return [scope.qualified(net.name)]
    return list(dict.fromkeys(
        name for n in scope.parent.nets.values() if any(c in outer for c in n.connections)
        for name in _outer_names(scope.parent, n)
    ))


def _find_in(design: Design, text: str) -> Signal:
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

    net: str  # the original net in the routes file, or the part of it that passes through
    source: str  # the original net's name there
    part: Part  # the bits of it
    local: str  # the name that the original net has in the module that has the instance
    instance: str  # the block it passes through
    module: str  # the module it is in, which is the instance's layout
    name: str
    width: int
    in_port: str
    out_port: str
    in_net: str  # the net driving in_port, or the part of it
    out_net: str  # the net driven by out_port (a new net), or the part of it
    registers: int = 0  # between in_port and out_port; none means a plain wire
    # The blocks inside a wrapper that carry the net, instead of a wire in the wrapper.
    inside: tuple[str, ...] = ()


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
    # The feedthroughs of a wrapper that go through the blocks inside it.
    inside: set[str] = field(default_factory=set)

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
    new_net: str  # or the net it already has, if `moves` is false
    via: tuple[str, ...]  # the blocks on the way from the driver
    cycles: int  # added by their registers
    moves: bool = True


@dataclass(frozen=True)
class NewNet:
    """A net to declare in a module, with the declaration of the net it continues."""

    scope: str  # the path of the module's instance
    name: str
    original: str
    declaration: Declaration


@dataclass(frozen=True)
class Journey:
    """How some bits of a net reach a sink from their driver."""

    part: Part
    via: tuple[str, ...]
    cycles: int


@dataclass
class NetRoute:
    net: str  # or the part of it that is routed
    driver: str
    paths: dict[str, list[str]]  # sink instance -> blocks from driver to sink
    latency: dict[str, int]  # sink instance -> clock cycles added by registers
    not_rerouted: list[str]  # where else the original net is still read, as `file:line`


@dataclass
class Plan:
    routes: list[NetRoute] = field(default_factory=list)
    layouts: list[Layout] = field(default_factory=list)
    feedthroughs: list[Feedthrough] = field(default_factory=list)
    reconnects: list[Reconnect] = field(default_factory=list)
    new_nets: list[NewNet] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def layout_of(self, instance: str) -> Layout | None:
        return next((x for x in self.layouts if instance in x.instances), None)

    def reconnect_of(self, connection: Connection, part: Part) -> Reconnect | None:
        return next((r for r in self.reconnects
                     if r.connection is connection and r.part.covers(part)), None)

    def journeys_to(self, sink: Connection, part: Part) -> list[Journey]:
        """How some bits of a flattened net reach one of its sinks."""
        assert isinstance(sink, FlatConnection)
        local = Part(part.low - sink.shift, part.width)
        net = next(n for n in sink.scope.nets.values()
                   if any(c is sink.source for c in n.connections))
        return [Journey(Part(j.part.low + sink.shift, j.part.width), j.via, j.cycles)
                for j in self._journeys(sink.scope, net, sink.source, local)]

    def _journeys(self, scope: Design, net: Net, sink: Connection, part: Part) -> list[Journey]:
        """The same in one module, for one of its nets, back to a driver in any module."""
        found = []
        for journey in self._in_module(sink, part):
            before = [j for driver in net.drivers if driver.part.overlaps(journey.part)
                      for j in self._before(scope, net, driver, driver.part.common(journey.part))]
            found += [Journey(j.part, j.via + journey.via, j.cycles + journey.cycles)
                      for j in before] or [journey]
        return found

    def _in_module(self, sink: Connection, part: Part) -> list[Journey]:
        """Only an output port of the module can have parts that differ."""
        found = [Journey(r.part.common(part), r.via, r.cycles) for r in self.reconnects
                 if r.connection is sink and r.part.overlaps(part)]
        at = part.low
        for routed in sorted(found, key=lambda j: j.part.low):
            if routed.part.low > at:
                found.append(Journey(Part(at, routed.part.low - at), (), 0))
            at = routed.part.end
        if at < part.end:
            found.append(Journey(Part(at, part.end - at), (), 0))
        return found

    def _before(self, scope: Design, net: Net, driver: Connection, part: Part) -> list[Journey]:
        """What bits of a net pass through before they reach the module, or leave a wrapper."""
        found = []
        if driver.instance == PORT:
            outer = outer_connections(scope, net)
            for n in scope.parent.nets.values() if scope.parent and outer else ():
                for c in n.connections:
                    if not any(c is o for o in outer):
                        continue
                    assert c.port_low is not None and scope.parent is not None
                    there = Part(c.port_low, c.part.width)
                    if there.overlaps(part):
                        shift = c.part.low - c.port_low
                        bits = there.common(part)
                        found += [
                            Journey(Part(j.part.low - shift, j.part.width), j.via, j.cycles)
                            for j in self._journeys(scope.parent, n, c,
                                                    Part(bits.low + shift, bits.width))
                        ]
        elif into := inside(scope, driver, part):
            shift = part.low - into.part.low
            port = next(c for c in into.net.connections if c.instance == PORT)
            found = [Journey(Part(j.part.low + shift, j.part.width), j.via, j.cycles)
                     for j in self._journeys(into.scope, into.net, port, into.part)]
        return found or [Journey(part, (), 0)]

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
    design = design.opened_to(spec.wrappers())  # `abut nets --open` may have opened more
    found: dict[tuple[str, Part], tuple[Design, Signal, list[Route]]] = {}
    for route in spec.routes:
        scope, signal = find_signal(design, route.net)
        key = scope.qualified(signal.net.name), signal.part
        found.setdefault(key, (scope, signal, []))[2].append(route)

    flat = flatten(design)
    plan = Plan(layouts=_layouts(flat, spec.modules))
    routed: list[_Routed] = []
    for key in sorted(found, key=lambda k: (k[0], k[1].low, k[1].width)):
        scope, signal, routes = found[key]
        name = scope.qualified(str(signal))
        reason = unroutable_reason(signal)
        if reason:
            raise AbutError(f"net `{name}` cannot be routed: it {reason}")
        router = _Router(plan, name, key[0], signal.part, routed)
        router.route(scope, signal, routes)
    _check_overlaps_at_ports(routed)
    for nets in spec.aligned:
        _check_aligned(design, flat, nets, plan)
    for layout in plan.layouts:
        _check_in_place(flat, layout)
        _check_wrappers(design, layout, plan)
    plan.warnings = _skewed_parts(flat, plan)
    return plan


def _check_overlaps_at_ports(routed: list[_Routed]) -> None:
    """A route to an output port moves the driver, so other routes cannot start at its old net."""
    for a in routed:
        for b in routed:
            if a.to_port and a.net is b.net and a.part != b.part and a.part.overlaps(b.part):
                raise AbutError(
                    f"net `{a.name}` is routed to {_port_text(a.scope)}, and `{b.name}` has some "
                    "of the same bits; name the same bits in both routes"
                )


def _port_text(scope: Design) -> str:
    return f"the output of {scope.path}" if scope.path else "the top module's port"


def _check_wrappers(design: Design, layout: Layout, plan: Plan) -> None:
    """A change in a wrapper with several instances would change all of them."""
    changed = layout.feedthroughs or layout.is_copy
    for scope in design.scopes():
        for name in layout.instances if changed else ():
            if name in scope.instances:
                _check_used_once(scope, f"{name} needs a changed connection")
        if scope.path in layout.instances and layout.is_copy:
            for inner in scope.scopes():
                if any(f.instance in inner.instances for f in plan.feedthroughs) or any(
                        r.connection.instance in inner.instances for r in plan.reconnects):
                    raise AbutError(
                        f"module `{layout.module}`: routes go into {scope.path}, and abut cannot "
                        "change what is inside a copy yet; leave out the [[module]] entry"
                    )


def _check_used_once(scope: Design, why: str) -> None:
    at: Design | None = scope
    while at is not None and at.parent is not None:
        count = at.parent.modules[at.top].instance_count
        if count != 1:
            raise AbutError(
                f"{why}, but it is inside {at.path}, and module `{at.top}` has {count} instances. "
                "Routes into a module that is used more than once are not supported yet"
            )
        at = at.parent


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
            groups = [Group(f"{name}__{i.replace('.', '__')}", [i]) for i in instances[name]]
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


def _check_aligned(design: Design, flat: Design, names: list[str], plan: Plan) -> None:
    """Nets that belong together must reach an instance that reads them at the same time."""
    arrivals: dict[str, dict[str, set[int]]] = {}  # instance -> net -> cycles
    for name in names:
        try:
            scope, signal = find_signal(design, name)
        except AbutError as e:
            raise AbutError(f"[[aligned]]: {e}") from e
        for sink in flat.nets[scope.qualified(signal.net.name)].sinks:
            if sink.part.overlaps(signal.part):
                nets = arrivals.setdefault(sink.instance, {})
                journeys = plan.journeys_to(sink, sink.part.common(signal.part))
                nets.setdefault(name, set()).update(j.cycles for j in journeys)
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
            for journey in plan.journeys_to(sink, sink.part):
                part = journey.part
                bits = signal_of(net, part) or f"{net.name}, bits {part.low} to {part.end - 1}"
                parts[str(bits)] = journey.cycles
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


@dataclass(frozen=True)
class _Routed:
    """A net or part of one that has routes, in one of the modules it is in."""

    name: str  # in the routes file
    scope: Design
    net: Net
    part: Part
    to_port: bool  # if so, its driver moved to a new net


@dataclass(frozen=True)
class _Leg:
    """What one route does in one module."""

    route: Route
    via: list[str]
    to: list[str]
    everything: bool = False  # it goes to every sink in the module
    # Its blocks come before others outside the module, so any sink here needs a route itself.
    passing: bool = False
    leaves: bool = False  # it goes to an output of the module, for others outside it


@dataclass(frozen=True)
class _Tree:
    """The routes of a net in one module, with the blocks inside wrappers in full."""

    driver: str
    paths: dict[str, list[str]]  # sink -> blocks from the driver to the sink
    latency: dict[str, int]
    left: list[str]  # the sinks without a route, which get the net where it enters the module


class _Router:
    """Plans the routes of one net, or part of one.

    A route that goes into a wrapper is split into a leg for each module. In the outer
    module the wrapper is a block like any other. Inside it, the leg starts or ends at a
    port of the wrapper: one that it has, or a new one.
    """

    def __init__(self, plan: Plan, name: str, source: str, part: Part, routed: list[_Routed]):
        self.plan = plan
        self.name = name  # in the routes file
        self.source = source  # the same without a select
        self.part = part
        self.routed = routed
        self.clocks: dict[str, str] = {}  # clock net -> a block with registers that uses it
        self.not_rerouted: list[str] = []
        self.feedthrough = ""  # the default name

    def fail(self, text: str) -> NoReturn:
        raise AbutError(f"net `{self.name}`{text}")

    def route(self, scope: Design, signal: Signal, routes: list[Route]) -> None:
        self.feedthrough = identifier(signal.net.name, signal.select)
        port = signal.net.name if any(s.instance == PORT for s in signal.sinks) else None
        if port and any(port in (r.to or []) for r in routes) and port in scope.instances:
            self.fail(f": `to` lists {port}, which is both an output port of the top module "
                      "and an instance; rename one of them")
        legs = []
        for r in routes:
            for name in [*r.via, *(r.to or [])]:
                if scope.path and not name.startswith(f"{scope.path}."):
                    self.fail(f" is inside {scope.path}, and {name} is not. A route that leaves "
                              "the module of its net is not supported yet")
            # A route names the port by its own name.
            to = [PORT if name == port else name for name in r.to or []]
            legs.append(_Leg(r, r.via, to, everything=r.to is None))
        tree = self._plan(scope, signal, legs)
        ends = [name for r in routes for name in r.to or []]
        for name in ends:
            if ends.count(name) > 1:
                self.fail(f": more than one route goes to {name}")
        self.plan.routes.append(NetRoute(self.name, tree.driver, tree.paths, tree.latency,
                                         list(dict.fromkeys(self.not_rerouted))))

    # Splitting routes into legs

    def _resolve(self, scope: Design, signal: Signal, legs: list[_Leg], output: str) -> list[_Leg]:
        """List the sinks of the legs that go to all of them, and check that they can be."""
        driver = signal.drivers[0].instance
        sinks = {s.instance for s in signal.sinks} - {driver}
        if scope.path:
            sinks -= {PORT, NEW_OUTPUT}  # a leg only goes there if it leaves the module
        reads = signal.other_reads
        places = ", ".join(reads)
        inner = "the top module" if not scope.path else scope.path
        if output == PORT and scope.path:
            to_port = any(leg.leaves for leg in legs)
        else:
            to_port = PORT in sinks and any(leg.everything or PORT in leg.to for leg in legs)
        if reads and to_port:
            self.fail(f" cannot be routed to {_port_text(scope)}: it is also read at {places}, "
                      "which abut cannot move to the driver's side of the feedthroughs")
        elsewhere = (f"is read at {places}, which abut cannot reroute; only port connections of "
                     f"instances directly in {inner} are supported")
        if not sinks and not scope.path:
            self.fail(" has no sinks to route to" + (f": it {elsewhere}" if reads else ""))
        self.not_rerouted += reads
        result = []
        for leg in legs:
            to = leg.to
            if leg.everything:
                if reads:
                    listed = f", e.g. `to = [\"{min(sinks)}\"]`" if sinks else " in `to`"
                    self.fail(f" {elsewhere}. To route only some sinks and leave the rest on the "
                              f"original net, list them{listed}")
                left = sorted(s for s in sinks
                              if not any(v == s or v.startswith(f"{s}.") for v in leg.via))
                if leg.passing and left:
                    self.fail(f" also goes to {', '.join(left)}, which the route would have to "
                              f"come back into {scope.path} for; list the sinks in `to`, and give "
                              "these a route of their own")
                to = [] if leg.passing else sorted(sinks)
            result.append(replace(leg, to=[*to, *([output] if leg.leaves else [])]))
        return result

    def _head(self, scope: Design, name: str, what: str) -> str:
        """The instance in this module that is, or contains, a block."""
        if name in (PORT, NEW_OUTPUT):
            return name
        rest = name[len(scope.path) + 1:] if scope.path else name
        head = scope.qualified(rest.partition(".")[0])
        if head != name and head not in scope.wrappers:
            self.fail(f": {what} {name} is not in the design")
        return head

    def _split(self, scope: Design, driver: str,
               legs: list[_Leg]) -> tuple[list[_Leg], dict[str, list[_Leg]]]:
        """The legs in this module, and those in each of its wrappers."""
        outer: list[_Leg] = []
        inner: dict[str, list[_Leg]] = {}
        whole: set[str] = set()  # wrappers that a route passes through as one block
        for leg in legs:
            runs = {}  # wrapper -> the blocks in it
            heads: list[str] = []
            for head, blocks in itertools.groupby(
                    leg.via, lambda v: self._head(scope, v, "via instance")):
                run = list(blocks)
                if head in heads:
                    self._comes_back(head)
                heads.append(head)
                if run == [head]:
                    whole.add(head)
                elif head in run:
                    self._both(head)
                else:
                    runs[head] = run
            if driver in runs and heads[0] != driver:
                self._comes_back(driver)
            starts = driver in runs
            blocks_after = heads[1:] if starts else heads
            last = heads[-1] if heads else None

            targets: list[str] = []  # in this module
            deep: dict[str, list[str]] = {}  # inside each wrapper
            for name in leg.to:
                if name in leg.via:
                    continue  # it reads the net on the way
                head = self._head(scope, name, "sink")
                if head != name:
                    deep.setdefault(head, []).append(name)
                elif head not in runs:
                    targets.append(name)
                elif not leg.everything:
                    self.fail(f": a route goes through blocks inside {head}, so its `to` must "
                              f"list the blocks there, not {head}")
            for head in deep:
                if (head in runs and head != last) or (head == driver and blocks_after):
                    self._comes_back(head)

            beyond = [t for t in targets if t not in blocks_after]
            beyond += [h for h in deep if h not in blocks_after and h != driver]
            ends_in = last if last in runs and not beyond else None
            for head, run in runs.items():
                inner.setdefault(head, []).append(_Leg(
                    leg.route, run, deep.pop(head, []), everything=leg.everything,
                    passing=head != last, leaves=head != ends_in))
            for head, names in deep.items():
                inner.setdefault(head, []).append(_Leg(leg.route, [], names))
            if ends_in is not None:
                if ends_in == driver:
                    continue
                blocks_after, beyond = blocks_after[:-1], [ends_in]
            elif not beyond and not blocks_after and driver in deep:
                continue
            if driver in scope.wrappers and not starts:
                inner.setdefault(driver, []).append(_Leg(leg.route, [], [], leaves=True))
            outer.append(replace(leg, via=blocks_after, to=beyond, everything=False,
                                 passing=False, leaves=False))

        for head, inside_legs in list(inner.items()):
            exits = {tuple(x.via) for x in inside_legs if x.leaves}
            if not any(x.via or x.to for x in inside_legs):
                del inner[head]
            elif exits == {()}:  # only from the driver's own port, so nothing changes there
                inner[head] = [x for x in inside_legs if x.via or x.to]
            elif len(exits) > 1:
                after = " and ".join(sorted(x[-1] if x else "its driver" for x in exits))
                self.fail(f" would leave {head} after both {after}; it can leave a module only "
                          "once")
        for head in whole:
            if any(leg.via for leg in inner.get(head, [])):
                self._both(head)
        return outer, inner

    def _comes_back(self, head: str) -> NoReturn:
        self.fail(f" would leave {head} and come back into it; this is not supported yet")

    def _both(self, head: str) -> NoReturn:
        self.fail(f" passes through {head} both as a whole and through blocks inside it")

    # Planning the legs in one module

    def _plan(self, scope: Design, signal: Signal, legs: list[_Leg], output: str = PORT,
              start: str | None = None, end: str | None = None) -> _Tree:
        """Plan the legs in a module and in its wrappers.

        `output` is where the legs that leave the module go. `start` is the module's new input
        and `end` its new output, if it needs them.
        """
        driver = signal.drivers[0].instance
        legs = self._resolve(scope, signal, legs, output)
        outer, inner = self._split(scope, driver, legs)
        paths = self._paths(scope, signal, outer, inner)
        for leg in inner.get(driver, []):
            if leg.via and leg.leaves:
                self._check_exit(scope, signal, paths, leg.via[-1])
        if any(leg.via for leg in legs):
            _check_used_once(scope, f"net `{self.name}` is routed through {scope.path}"
                             if scope.path else "")

        # Blocks strictly inside a path carry the net through.
        interior = {node for path in paths.values() for node in path[1:-1]}
        own_ports = {node: self._own_port(signal, node, node in inner)
                     for node in sorted(interior)}

        # Merge the paths into a tree rooted at the driver, so that a block shared
        # by several paths gets one feedthrough, not one per sink.
        parent: dict[str, str] = {}
        for path in paths.values():
            for a, b in itertools.pairwise(path):
                if parent.setdefault(b, a) != a:
                    self.fail(f" reaches {b} from both {parent[b]} and {a}; its routes must "
                              "form a tree")

        # What each block's feedthrough is called, and its registers. Routes that share a
        # block must agree.
        names: dict[str, str] = {}
        registers: dict[str, int] = {}
        for leg in outer:
            for node in leg.via:
                name = self._feedthrough_name(leg.route, node)
                if names.setdefault(node, name) != name:
                    self.fail(f": its routes use both feedthrough `{names[node]}` and `{name}` "
                              f"in {node}")
                count = 0 if node in inner else leg.route.registers_in(node)
                if registers.setdefault(node, count) != count:
                    self.fail(f": its routes ask for both {registers[node]} and {count} "
                              f"register(s) in {node}")

        # Plan what is inside each wrapper, to know what the net passes through there.
        trees = {node: self._plan_inside(scope, signal, node, inner[node],
                                         names.get(node), own_ports.get(node))
                 for node in inner}
        blocks: dict[str, tuple[str, ...]] = {node: (node,) for node in interior}
        cycles = dict(registers)
        for node in interior & set(trees):
            exit_ = trees[node].paths[NEW_OUTPUT]
            blocks[node], cycles[node] = tuple(exit_[1:-1]), trees[node].latency[NEW_OUTPUT]

        # The signal leaving each block on the tree is the original net for the driver
        # and a new net for each feedthrough.
        net = signal.net
        leaving = {driver: net.name}
        leaving |= {n: feedthrough_net(net.name, n.rpartition(".")[2]) for n in sorted(interior)}
        if PORT in paths:
            # The port keeps its name, so the last block before it drives the original net,
            # and the driver a new one.
            leaving[driver] = feedthrough_net(net.name, driver.rpartition(".")[2])
            leaving[parent[PORT]] = net.name
        new_nets = {n: name for n, name in leaving.items() if name != net.name}
        full = {node: name + signal.select for node, name in leaving.items()}
        if start is not None:
            leaving[driver] = full[driver] = start
        if end is not None:
            last = parent[NEW_OUTPUT]
            new_nets.pop(last)
            leaving[last] = full[last] = end
            self._check_end(signal, paths, last)
        for name in new_nets.values():
            self._declare(scope, net, name)

        for node in sorted(interior):
            into = blocks[node] if node in inner else ()
            self._add_feedthrough(scope, signal, node, names[node], registers[node],
                                  own_ports[node], full[parent[node]], full[node], into)

        if PORT in paths:
            self._move_driver(scope, signal, paths, leaving[driver])
        self.routed.append(_Routed(self.name, scope, net, signal.part, PORT in paths))

        latency = {sink: sum(cycles[n] for n in path[1:-1]) for sink, path in paths.items()}
        through = {sink: [b for n in path[1:-1] for b in blocks[n]]
                   for sink, path in paths.items()}
        for sink in signal.sinks:
            if sink.instance not in paths or sink.instance == NEW_OUTPUT:
                continue
            port = f"{sink.instance}.{sink.port}"
            if sink.instance != PORT and not signal.part.covers(sink.part):
                self.fail(f": {port} also reads other bits, as `{signal_of(net, sink.part)}`; "
                          "route all of them, or list the other sinks in `to`")
            part = sink.part.common(signal.part)
            if self.plan.reconnect_of(sink, part):
                self.fail(f": another route already goes to {port}")
            to_net = leaving[paths[sink.instance][-2]]
            self.plan.reconnects.append(Reconnect(
                sink, part, to_net, tuple(through[sink.instance]), latency[sink.instance],
                moves=sink.instance != PORT and to_net != net.name))
        return self._join(signal, driver, legs, paths, through, latency, trees)

    def _join(self, signal: Signal, driver: str, legs: list[_Leg], paths: dict[str, list[str]],
              through: dict[str, list[str]], latency: dict[str, int],
              trees: dict[str, _Tree]) -> _Tree:
        """Put the paths in this module and in its wrappers together."""
        joined: dict[str, list[str]] = {}
        added: dict[str, int] = {}
        start, before = [driver], 0
        if driver in trees:
            tree = trees[driver]
            start = tree.paths[PORT][:-1] if PORT in tree.paths else [tree.driver]
            before = tree.latency.get(PORT, 0)
            for sink, path in tree.paths.items():
                if sink != PORT:
                    joined[sink], added[sink] = path, tree.latency[sink]
        # The wrappers that a route goes to as a whole.
        listed = {name for leg in legs for name in leg.to
                  if not any(v.startswith(f"{name}.") for v in leg.via)}
        left = [s.instance for s in signal.sinks
                if s.instance not in paths and s.instance not in (PORT, NEW_OUTPUT)]
        for sink in paths:
            path, cycles = [*start, *through[sink]], before + latency[sink]
            if sink not in trees or sink in listed:
                joined[sink], added[sink] = [*path, sink], cycles
            if sink in trees:
                for end, rest in trees[sink].paths.items():
                    if end != NEW_OUTPUT:
                        joined[end] = [*path, *rest[1:]]
                        added[end] = cycles + trees[sink].latency[end]
                if not through[sink]:
                    left += trees[sink].left
                    continue
                for end in trees[sink].left:
                    joined[end], added[end] = [*path, end], cycles
        return _Tree(start[0], joined, added, left)

    def _paths(self, scope: Design, signal: Signal, legs: list[_Leg],
               inner: dict[str, list[_Leg]]) -> dict[str, list[str]]:
        """The instances each routed sink's signal passes through, driver and sink included."""
        driver = signal.drivers[0].instance
        sinks = {s.instance for s in signal.sinks} - {driver}
        paths: dict[str, list[str]] = {}
        ends: set[str] = set()  # the sinks that a route goes to, not those it passes through

        def add(sink: str, path: list[str]) -> None:
            if paths.setdefault(sink, path) != path:
                self.fail(f" reaches {sink} by two paths; its routes must form a tree")

        for leg in legs:
            for name in leg.via:
                if name not in scope.instances:
                    self.fail(f": via instance {name} is not in the design")
                if name == driver:
                    self.fail(f": via instance {name} is the net's driver")
                ports = feedthrough_ports(self._feedthrough_name(leg.route, name))
                clash = set(ports) & scope.modules[scope.instances[name].module].port_names
                if clash:
                    self.fail(f": {name} already has port(s) {', '.join(sorted(clash))}; "
                              "has this design already been routed?")
            # A block that reads the net gets it where the route arrives, and passes it on.
            for i, name in enumerate(leg.via):
                if name in sinks:
                    add(name, [driver, *leg.via[:i], name])
            beyond = [s for s in leg.to if s not in leg.via]
            if not beyond:
                self.fail(f": its route goes to nothing beyond {leg.via[-1]}; "
                          f"leave {leg.via[-1]} out of `via`")
            for sink in beyond:
                if sink not in sinks:
                    if sink in inner and leg.route.to is None:
                        self.fail(f": its route goes to nothing beyond {leg.route.via[-1]}; "
                                  f"leave {leg.route.via[-1]} out of `via`")
                    self.fail(f" has no sink on {sink}")
                if sink in ends and sink not in inner:
                    self.fail(f": more than one route goes to {sink}")
                ends.add(sink)
                add(sink, [driver, *leg.via, sink])
        return paths

    def _plan_inside(self, scope: Design, signal: Signal, node: str, legs: list[_Leg],
                     name: str | None, own_port: str | None) -> _Tree:
        """Plan the legs inside a wrapper, from or to the port that connects it to the net."""
        wrapper = scope.wrappers[node]
        is_driver = node == signal.drivers[0].instance
        ends = [c for c in (signal.drivers if is_driver else signal.sinks) if c.instance == node]
        leaves = not is_driver and any(leg.leaves for leg in legs)
        start = None
        if ends:
            (end,) = [c for c in ends if c.port == own_port] or ends[:1]
            if not end.part.covers(signal.part) or len(ends) > 1:
                found = " and ".join(f"{c.port} connects to `{signal_of(signal.net, c.part)}`"
                                     for c in ends)
                self.fail(f" is routed inside {node}, so one port of {node} must connect to all "
                          f"of it, and no other, but {found}")
            into = inside(scope, end, signal.part)
            if into is None:
                self.fail(f" cannot be followed into {node}: it needs a port that is declared as "
                          f"a net of the same name, and connects to nets as they are, but "
                          f"{end.port} is not like that")
            net, part = into.net, into.part
        else:
            assert name is not None  # a wrapper that does not read the net is on the way
            start, _ = feedthrough_ports(name)
            net = self._new_net(wrapper, name, signal.part.width)
            part = net.whole
        output = feedthrough_ports(name)[1] if leaves and name else None
        for port in (start, output):
            if port in wrapper.nets:
                self.fail(f": {node} already has a net `{port}`")
        if output is not None:
            net = replace(net, connections=[*net.connections, Connection(
                NEW_OUTPUT, output, Direction.IN, part.width, part, net.declaration.span)])
        inner = signal_of(net, part)
        if inner is None:
            self.fail(f" is not a single part of `{net.name}` in {node}")
        reason = unroutable_reason(inner)
        if reason:
            self.fail(f" cannot be routed inside {node}: there it is `{inner}`, which {reason}")
        return self._plan(wrapper, inner, legs, PORT if is_driver else NEW_OUTPUT, start, output)

    def _new_net(self, wrapper: Design, name: str, width: int) -> Net:
        """The net of a wrapper's new input, which nothing in the wrapper reads yet."""
        type_ = NetType(width, bounds=(width - 1, 0), element=NetType(1))
        nowhere = Span(None, 0, 0)
        return Net(f"ft_{name}", type_, Declaration(logic(width).strip(), "", nowhere), [
            Connection(PORT, f"ft_{name}_in", Direction.OUT, width, Part(0, width), nowhere)])

    def _check_exit(self, scope: Design, signal: Signal, paths: dict[str, list[str]],
                    last: str) -> None:
        """If the driver's wrapper is left after another block, that is so for every sink."""
        driver = signal.drivers[0].instance
        missed = [f"the output of {scope.path}" if s.instance == PORT and scope.path
                  else _reader(s.instance) for s in signal.sinks
                  if s.instance != driver and s.instance not in paths]
        missed += signal.other_reads
        if missed:
            self.fail(f" would leave {driver} after {last}, also on the way to "
                      f"{', '.join(dict.fromkeys(missed))}, which no route through {last} goes to")

    def _check_end(self, signal: Signal, paths: dict[str, list[str]], last: str) -> None:
        """The new output is a plain vector with only the routed bits."""
        for sink in signal.sinks:
            path = paths.get(sink.instance, [])
            if len(path) > 1 and path[-2] == last and sink.instance != NEW_OUTPUT and (
                    sink.part != signal.net.whole):
                self.fail(f" leaves the module of {last} right after {last}, and "
                          f"{sink.instance} reads a part of it there; this is not supported yet")

    def _declare(self, scope: Design, net: Net, name: str) -> None:
        if name in scope.nets:
            self.fail(f": net name `{name}` already exists in {scope.path or 'the top module'}")
        new = NewNet(scope.path, name, net.name, net.declaration)
        if new not in self.plan.new_nets:
            self.plan.new_nets.append(new)

    def _own_port(self, signal: Signal, instance: str, entered: bool) -> str | None:
        """The port by which a block reads a net that it passes on, or None if it does not."""
        ports = [s for s in signal.sinks if s.instance == instance]
        for c in ports:
            # Not a concatenation, nor a net of another width. A route into a wrapper can
            # take what it needs from the port.
            if (c.part == signal.part and c.width == c.part.width) or (
                    entered and c.part.covers(signal.part)):
                return c.port
        if ports:
            found = " and ".join(f"the {c.width}-bit port {c.port} reads "
                                 f"`{signal_of(signal.net, c.part)}`" for c in ports)
            self.fail(f" passes through {instance}, which also reads it. To pass it on, one "
                      f"port of {instance} must connect to exactly `{signal}`, but {found}")
        return None

    def _feedthrough_name(self, route: Route, instance: str) -> str:
        return route.feedthrough_in(instance) or self.feedthrough

    def _add_feedthrough(self, scope: Design, signal: Signal, node: str, name: str,
                         registers: int, own_port: str | None, in_net: str, out_net: str,
                         into: tuple[str, ...]) -> None:
        width = signal.part.width
        module = scope.modules[scope.instances[node].module]
        layout = self.plan.layout_of(node)
        if layout is None:
            self.fail(
                f" needs a feedthrough in {node}, but module `{module.name}` has "
                f"{module.instance_count} instances. Add a [[module]] entry for it to the routes "
                'file with `layout = "shared"` to give all of them the feedthrough, "unique" to '
                "give each its own copy of the module, or `groups`"
            )
        for ft in self.plan.feedthroughs:
            if (ft.instance, ft.name) == (node, name):
                raise AbutError(
                    f"nets `{ft.net}` and `{self.name}` both use feedthrough `{name}` in {node}")
        if layout.feedthroughs.setdefault(name, width) != width:
            self.fail(f" has {width} bit(s), but feedthrough `{name}` of module "
                      f"`{layout.name}` has {layout.feedthroughs[name]}")
        if layout.registers.setdefault(name, registers) != registers:
            self.fail(f" needs {registers} register(s) in {node}, but feedthrough `{name}` of "
                      f"module `{layout.name}` has {layout.registers[name]}")
        if layout.own_ports.setdefault(name, own_port) != own_port:
            self.fail(
                f": feedthrough `{name}` of module `{layout.name}` cannot continue "
                f"{_described(own_port)} in {node} and {_described(layout.own_ports[name])} in "
                "another instance; give them different `feedthrough` names"
            )
        if into:
            layout.inside.add(name)
        if registers:
            self.clocks.setdefault(self._clock_net(scope, node, layout), node)
            if len(self.clocks) > 1:
                (net1, block1), (net2, block2) = self.clocks.items()
                self.fail(f" has registers on different clocks: `{net1}` in {block1} and "
                          f"`{net2}` in {block2}")
        for ft in self.plan.feedthroughs:
            if ft.instance == node and ft.source == self.source and ft.part.overlaps(self.part):
                raise AbutError(
                    f"nets `{ft.net}` and `{self.name}` both take some of the same bits through "
                    f"{node}; use one route for them, with every sink in its `to`"
                )
        in_port, out_port = feedthrough_ports(name)
        self.plan.feedthroughs.append(Feedthrough(
            net=self.name,
            source=self.source,
            part=self.part,
            local=signal.net.name,
            instance=node,
            module=layout.name,
            name=name,
            width=width,
            in_port=own_port or in_port,
            out_port=out_port,
            in_net=in_net,
            out_net=out_net,
            registers=registers,
            inside=into,
        ))

    def _move_driver(self, scope: Design, signal: Signal, paths: dict[str, list[str]],
                     new_net: str) -> None:
        """Move the driver of an output port, and the sinks without a route, to a new net."""
        (driver,) = signal.drivers
        staying = [s for s in signal.sinks if s.instance not in paths]
        for connection in [driver, *staying]:
            if not signal.part.covers(connection.part):
                self.fail(
                    f": {connection.instance}.{connection.port} also connects to other bits, as "
                    f"`{signal_of(signal.net, connection.part)}`. A route to "
                    f"{_port_text(scope)} moves this connection to another net, so it must have "
                    "all of its bits"
                )
            self.plan.reconnects.append(Reconnect(connection, connection.part, new_net, (), 0))

    def _clock_net(self, scope: Design, instance: str, layout: Layout) -> str:
        """The net, or the bit of one, that clocks the registers in an instance."""
        module = layout.module
        if layout.clock is None:
            self.fail(f" needs a register in {instance}, but the routes file does not name a "
                      f"clock. Add `clock = \"<port>\"` to a [[module]] entry for `{module}`")
        for candidate in scope.nets.values():
            for c in candidate.connections:
                if (c.instance, c.port) == (instance, layout.clock):
                    if c.direction is not Direction.IN or c.width != 1:
                        raise AbutError(f"port `{layout.clock}` of module `{module}` cannot be a "
                                        "clock: it is not a one-bit input")
                    return _outermost(scope, candidate, c.part)
        self.fail(f" needs a register in {instance}, but its clock port `{layout.clock}` is not "
                  "connected to a net")


def _outermost(scope: Design, net: Net, part: Part) -> str:
    """What the routes file calls a part of a net."""
    for outer in outer_connections(scope, net):
        assert outer.port_low is not None and scope.parent is not None
        shift = outer.part.low - outer.port_low
        above = Part(part.low + shift, part.width)
        if outer.part.covers(above):
            holder = next(n for n in scope.parent.nets.values()
                          if any(c is outer for c in n.connections))
            return _outermost(scope.parent, holder, above)
    return scope.qualified(str(signal_of(net, part)))


def _described(own_port: str | None) -> str:
    return f"the module's own port `{own_port}`" if own_port else "a new input"


def logic(width: int) -> str:
    return "logic " if width == 1 else f"logic [{width - 1}:0] "
