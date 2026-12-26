"""The routes file: which blocks each net passes through.

abut does not know where blocks are placed. The user, or a placement tool,
decides the path of each net; abut turns the paths into RTL.
"""

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .errors import AbutError


@dataclass
class Route:
    """The path of one net from its driver to some or all of its sinks."""

    net: str
    via: list[str]  # instances to pass through, in order from the driver
    to: list[str] | None = None  # sink instances this route serves; None means all of them
    feedthrough: str | None = None  # names the feedthroughs it uses; None means after the net
    names: dict[str, str] = field(default_factory=dict)  # instance -> name, where it differs

    def feedthrough_in(self, instance: str) -> str:
        """The name of the feedthrough this route uses in one of its blocks."""
        return self.names.get(instance) or self.feedthrough or self.net


@dataclass
class Group:
    """Instances that share one layout. Its name is the name of their module."""

    name: str
    instances: list[str]


@dataclass
class ModuleChoice:
    """How the instances of a repeated module share layouts: `layout` or `groups`."""

    name: str
    layout: str | None = None  # "shared" or "unique"
    groups: list[Group] | None = None


@dataclass
class RouteSpec:
    top: str
    routes: list[Route]
    modules: list[ModuleChoice] = field(default_factory=list)


def load_routes(path: Path) -> RouteSpec:
    try:
        data = tomllib.loads(Path(path).read_text())
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise AbutError(f"cannot read routes file {path}: {e}") from e
    return parse_routes(data, source=str(path))


def parse_routes(data: dict, source: str = "routes") -> RouteSpec:
    def fail(msg: str):
        raise AbutError(f"{source}: {msg}")

    def check_keys(table: dict, known: set[str], where: str) -> None:
        unknown = sorted(set(table) - known)
        if unknown:
            fail(f"unknown key(s) in {where}: {', '.join(unknown)}")

    def is_names(value) -> bool:
        return isinstance(value, list) and value != [] and all(isinstance(v, str) for v in value)

    def is_identifier(value) -> bool:
        return isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", value) is not None

    check_keys(data, {"top", "route", "module"}, "the file")
    top = data.get("top")
    if not isinstance(top, str):
        fail("`top` must name the top module")
    entries = data.get("route", [])
    if not (isinstance(entries, list) and all(isinstance(e, dict) for e in entries)):
        fail("routes must be written as [[route]] tables")

    routes = []
    for entry in entries:
        check_keys(entry, {"net", "via", "to", "feedthrough"}, "a [[route]]")
        net = entry.get("net")
        if not isinstance(net, str):
            fail("each [[route]] needs a `net`")
        via, names = entry.get("via"), {}
        if isinstance(via, list):
            for block in via:
                if not isinstance(block, dict):
                    continue
                check_keys(block, {"instance", "feedthrough"}, f"`via` of the route for {net}")
                if not isinstance(block.get("instance"), str):
                    fail(f"route for {net}: each table in `via` needs an `instance`")
                if not is_identifier(block.get("feedthrough")):
                    fail(f"route for {net}: `feedthrough` of {block['instance']} in `via` "
                         "must be an identifier")
                names[block["instance"]] = block["feedthrough"]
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
        routes.append(Route(net=net, via=via, to=to, feedthrough=feedthrough, names=names))

    entries = data.get("module", [])
    if not (isinstance(entries, list) and all(isinstance(e, dict) for e in entries)):
        fail("modules must be written as [[module]] tables")
    modules = []
    for entry in entries:
        check_keys(entry, {"name", "layout", "groups"}, "a [[module]]")
        name = entry.get("name")
        if not isinstance(name, str):
            fail("each [[module]] needs a `name`")
        if name in [m.name for m in modules]:
            fail(f"module {name} has more than one [[module]] entry")
        layout, groups = entry.get("layout"), entry.get("groups")
        if (layout is None) == (groups is None):
            fail(f"module {name}: give either `layout` or `groups`")
        if groups is None:
            if layout not in ("shared", "unique"):
                fail(f'module {name}: `layout` must be "shared" or "unique"')
            modules.append(ModuleChoice(name=name, layout=layout))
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
        modules.append(ModuleChoice(name=name, groups=parsed))
    return RouteSpec(top=top, routes=routes, modules=modules)
