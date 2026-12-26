"""The routes file: which blocks each net passes through.

abut does not know where blocks are placed. The user, or a placement tool,
decides the path of each net; abut turns the paths into RTL.
"""

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn, TypeGuard

from .errors import AbutError


@dataclass
class Route:
    """The path of one net, or part of one, from its driver to some or all of its sinks."""

    net: str  # such as `bus` or `bus[7:0]`
    via: list[str]  # instances to pass through, in order from the driver
    to: list[str] | None = None  # sink instances this route serves; None means all of them
    feedthrough: str | None = None  # names the feedthroughs it uses; None means after the net
    names: dict[str, str] = field(default_factory=dict)  # instance -> name, where it differs
    registers: int = 0  # registers in each of its feedthroughs, one after the other
    own_registers: dict[str, int] = field(default_factory=dict)  # the same, where it differs

    def feedthrough_in(self, instance: str) -> str | None:
        """The name of the feedthrough this route uses in one of its blocks, if it gives one."""
        return self.names.get(instance) or self.feedthrough

    def registers_in(self, instance: str) -> int:
        return self.own_registers.get(instance, self.registers)


@dataclass
class Group:
    """Instances that share one layout. Its name is the name of their module."""

    name: str
    instances: list[str]


@dataclass
class ModuleChoice:
    """How the instances of a module share layouts (`layout` or `groups`), and its clock.

    A module with one instance needs neither `layout` nor `groups`.
    """

    name: str
    layout: str | None = None  # "shared" or "unique"
    groups: list[Group] | None = None
    clock: str | None = None  # the port that clocks registered feedthroughs


@dataclass
class RouteSpec:
    top: str
    routes: list[Route]
    modules: list[ModuleChoice] = field(default_factory=list)
    # Nets or parts that must have equal latency.
    aligned: list[list[str]] = field(default_factory=list)

    def wrappers(self) -> set[str]:
        """The paths of the instances that it looks inside.

        A net such as `req.addr` adds `req` too, which is not an instance.
        """
        names = [n for r in self.routes for n in [r.net, *r.via, *(r.to or [])]]
        names += [n for nets in self.aligned for n in nets]
        names += [i for m in self.modules for g in m.groups or [] for i in g.instances]
        found = set()
        for name in names:
            parts = name.partition("[")[0].split(".")
            found |= {".".join(parts[:i]) for i in range(1, len(parts))}
        return found


def load_routes(path: Path) -> RouteSpec:
    try:
        data = tomllib.loads(Path(path).read_text())
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise AbutError(f"cannot read routes file {path}: {e}") from e
    return parse_routes(data, source=str(path))


def parse_routes(data: dict[str, Any], source: str = "routes") -> RouteSpec:
    def fail(msg: str) -> NoReturn:
        raise AbutError(f"{source}: {msg}")

    def check_keys(table: dict[str, Any], known: set[str], where: str) -> None:
        unknown = sorted(set(table) - known)
        if unknown:
            fail(f"unknown key(s) in {where}: {', '.join(unknown)}")

    def is_names(value: object) -> TypeGuard[list[str]]:
        return isinstance(value, list) and value != [] and all(isinstance(v, str) for v in value)

    def is_identifier(value: object) -> TypeGuard[str]:
        return (isinstance(value, str)
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", value) is not None)

    def is_count(value: object) -> TypeGuard[int]:
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0

    check_keys(data, {"top", "route", "module", "aligned"}, "the file")
    top = data.get("top")
    if not isinstance(top, str):
        fail("`top` must name the top module")
    entries = data.get("route", [])
    if not (isinstance(entries, list) and all(isinstance(e, dict) for e in entries)):
        fail("routes must be written as [[route]] tables")

    routes = []
    for entry in entries:
        check_keys(entry, {"net", "via", "to", "feedthrough", "registers"}, "a [[route]]")
        net = entry.get("net")
        if not isinstance(net, str):
            fail("each [[route]] needs a `net`")
        via, names, own_registers = entry.get("via"), {}, {}
        if isinstance(via, list):
            for block in via:
                if not isinstance(block, dict):
                    continue
                check_keys(block, {"instance", "feedthrough", "registers"},
                           f"`via` of the route for {net}")
                name = block.get("instance")
                if not isinstance(name, str):
                    fail(f"route for {net}: each table in `via` needs an `instance`")
                if len(block) == 1:
                    fail(f"route for {net}: the table of {name} in `via` needs `feedthrough` "
                         "or `registers`")
                if "feedthrough" in block:
                    if not is_identifier(block["feedthrough"]):
                        fail(f"route for {net}: `feedthrough` of {name} in `via` "
                             "must be an identifier")
                    names[name] = block["feedthrough"]
                if "registers" in block:
                    if not is_count(block["registers"]):
                        fail(f"route for {net}: `registers` of {name} in `via` "
                             "must be a whole number")
                    own_registers[name] = block["registers"]
            via = [block["instance"] if isinstance(block, dict) else block for block in via]
        if not is_names(via):
            fail(f"route for {net}: `via` must list the instances to pass through")
        if len(set(via)) != len(via):
            fail(f"route for {net}: `via` lists an instance twice")
        to = entry.get("to")
        if to is not None and not is_names(to):
            fail(f"route for {net}: `to` must list sink instances")
        feedthrough = entry.get("feedthrough")
        if feedthrough is not None and not is_identifier(feedthrough):
            fail(f"route for {net}: `feedthrough` must be an identifier")
        registers = entry.get("registers", 0)
        if not is_count(registers):
            fail(f"route for {net}: `registers` must be a whole number")
        routes.append(Route(net=net, via=via, to=to, feedthrough=feedthrough, names=names,
                            registers=registers, own_registers=own_registers))

    entries = data.get("module", [])
    if not (isinstance(entries, list) and all(isinstance(e, dict) for e in entries)):
        fail("modules must be written as [[module]] tables")
    modules: list[ModuleChoice] = []
    for entry in entries:
        check_keys(entry, {"name", "layout", "groups", "clock"}, "a [[module]]")
        name = entry.get("name")
        if not isinstance(name, str):
            fail("each [[module]] needs a `name`")
        if name in [m.name for m in modules]:
            fail(f"module {name} has more than one [[module]] entry")
        layout, groups, clock = entry.get("layout"), entry.get("groups"), entry.get("clock")
        if clock is not None and not is_identifier(clock):
            fail(f"module {name}: `clock` must name a port of the module")
        if layout is None and groups is None and clock is not None:
            modules.append(ModuleChoice(name=name, clock=clock))
            continue
        if (layout is None) == (groups is None):
            fail(f"module {name}: give either `layout` or `groups`")
        if groups is None:
            if layout not in ("shared", "unique"):
                fail(f'module {name}: `layout` must be "shared" or "unique"')
            modules.append(ModuleChoice(name=name, layout=layout, clock=clock))
            continue
        if not (isinstance(groups, list) and groups and all(isinstance(g, dict) for g in groups)):
            fail(f"module {name}: `groups` must be a list of {{ name, instances }} tables")
        parsed = []
        for group in groups:
            check_keys(group, {"name", "instances"}, f"a group of module {name}")
            if not is_identifier(group.get("name")):
                fail(f"module {name}: each group needs a `name` that is an identifier")
            if not is_names(group.get("instances")):
                fail(f"module {name}: group {group['name']} must list its `instances`")
            parsed.append(Group(name=group["name"], instances=group["instances"]))
        modules.append(ModuleChoice(name=name, groups=parsed, clock=clock))

    entries = data.get("aligned", [])
    if not (isinstance(entries, list) and all(isinstance(e, dict) for e in entries)):
        fail("aligned nets must be written as [[aligned]] tables")
    aligned = []
    for entry in entries:
        check_keys(entry, {"nets"}, "an [[aligned]]")
        nets = entry.get("nets")
        if not is_names(nets) or len(set(nets)) != len(nets) or len(nets) < 2:
            fail("each [[aligned]] must list two or more different `nets`")
        aligned.append(nets)
    return RouteSpec(top=top, routes=routes, modules=modules, aligned=aligned)
