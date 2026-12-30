"""Command-line interface.

    abut nets  --top top rtl/*.sv                 list the nets between blocks
    abut plan  -r routes.toml rtl/*.sv            show the feedthroughs the routes need
    abut route -r routes.toml -o out/ rtl/*.sv    write the design with feedthroughs
"""

import argparse
import sys
from pathlib import Path

from . import __version__
from .connections import block_connections, notes
from .errors import AbutError
from .filelist import Sources, read_file_list
from .frontend import load_design
from .model import Design
from .planner import Plan, plan_feedthroughs
from .rewrite import rewrite, write_outputs
from .routes import load_routes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="abut", description=__doc__.split("\n")[0])
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser, routes_required: bool = True) -> None:
        p.add_argument("-r", "--routes", type=Path, required=routes_required,
                       help="routes TOML file")
        p.add_argument("--top", help="top module (default: `top` from the routes file)")
        p.add_argument("-I", "--include-dir", type=Path, action="append", default=[],
                       metavar="DIR", help="search DIR for `include files (repeatable)")
        p.add_argument("-D", "--define", action="append", default=[], metavar="NAME[=VALUE]",
                       help="define a preprocessor macro (repeatable)")
        p.add_argument("-f", "--file-list", dest="file_lists", action="append", default=[],
                       type=lambda name: (Path(name), False), metavar="FILE",
                       help="read the files, include directories and macros listed in FILE, "
                            "with paths relative to the current directory (repeatable)")
        p.add_argument("-F", dest="file_lists", action="append",
                       type=lambda name: (Path(name), True), metavar="FILE",
                       help="the same, with paths relative to FILE")
        p.add_argument("--allow-missing-modules", action="store_true",
                       help="accept modules without source, such as memories")
        p.add_argument("sources", nargs="*", type=Path, help="SystemVerilog source files")

    nets = sub.add_parser("nets", help="list the nets between blocks, to compare with a floorplan")
    add_common(nets, routes_required=False)
    nets.add_argument("--ports", action="store_true",
                      help="also list connections to the top module's own ports")
    nets.add_argument("--open", action="append", default=[], metavar="MODULE",
                      help="list the blocks inside MODULE instead of MODULE itself (repeatable)")
    add_common(sub.add_parser("plan", help="show the feedthroughs the routes need"))
    route = sub.add_parser("route", help="write the design with feedthroughs inserted")
    add_common(route)
    # --out-dir is the name OpenROAD-flow-scripts uses; see docs/openroad.md.
    route.add_argument("-o", "--out", "--out-dir", type=Path, required=True,
                       help="output directory")

    args = parser.parse_args(argv)
    if not args.routes and not args.top:
        parser.error("nets needs --top or --routes")
    if not args.sources and not args.file_lists:
        parser.error("the design's source files are missing: list them, or use -f or -F")
    try:
        return _run(args)
    except AbutError as e:
        print(f"abut: error: {e}", file=sys.stderr)
        return 2


def _run(args: argparse.Namespace) -> int:
    spec = load_routes(args.routes) if args.routes else None
    sources = Sources(args.sources, args.include_dir, args.define)
    for path, relative in args.file_lists:
        read_file_list(path, relative, sources)
    design = load_design(
        sources, args.top or (spec.top if spec else ""),
        open_instances=spec.wrappers() if spec else (),
        open_modules=args.open if args.command == "nets" else (),
        allow_missing=args.allow_missing_modules,
    )
    if design.missing_modules:
        print(f"warning: no source for {len(design.missing_modules)} module(s): "
              f"{', '.join(design.missing_modules)}", file=sys.stderr)

    plan = plan_feedthroughs(design, spec) if spec else None
    if args.command == "nets":
        _list_nets(design, plan, args.ports)
        return 0
    assert spec is not None and plan is not None  # `plan` and `route` require --routes
    _report(plan, [c.name for c in spec.modules if c.layout or c.groups])
    if args.command == "route":
        for path in write_outputs(rewrite(design, plan), args.out):
            print(f"wrote {path}")
    return 0


def _list_nets(design: Design, plan: Plan | None, ports: bool) -> None:
    connections = block_connections(design, plan, ports)
    rows: list[tuple[str, ...]] = [("net", "bits", "from", "to", "via")]
    rows += [(c.net, str(c.width), c.driver, c.sink, ", ".join(c.via) or "-") for c in connections]
    if plan is None:
        rows = [row[:-1] for row in rows]
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    for row in rows:
        cells = [text.rjust(w) if i == 1 else text.ljust(w)
                 for i, (text, w) in enumerate(zip(row, widths, strict=True))]
        print("  ".join(cells).rstrip())
    nets = len({c.net for c in connections})
    print(f"{nets} net(s) between blocks{' or ports' if ports else ''}, "
          f"{len(connections)} connection(s)")
    left_out = len(block_connections(design, ports=True)) - len(connections)
    if left_out:
        print(f"{left_out} connection(s) to the top module's ports not listed; "
              "--ports lists them")
    for note in notes(design, ports):
        print(f"note: {note}")


def _report(plan: Plan, repeated: list[str]) -> None:
    for route in plan.routes:
        for sink, path in route.paths.items():
            cycles = route.latency[sink]
            added = f", {cycles} cycle{'' if cycles == 1 else 's'}"
            print(f"{route.net}: {' -> '.join(path)}{added if any(route.latency.values()) else ''}")
        if route.not_rerouted:
            print(f"  not rerouted: {route.net} is still read at {', '.join(route.not_rerouted)}")
    for ft in plan.feedthroughs:
        if ft.inside:
            print(f"  through {ft.instance} ({ft.module}): {ft.in_port} -> {ft.out_port}, "
                  f"{ft.width} bit(s), by way of {', '.join(ft.inside)}")
            continue
        print(f"  feedthrough in {ft.instance} ({ft.module}): {ft.in_port} -> {ft.out_port}, "
              f"{ft.width} bit(s)" + (f", {ft.registers} register(s)" if ft.registers else ""))
    for split in plan.splits:
        if split.left:
            print(f"  {split.reader}: {', '.join(split.left)} "
                  f"{'has' if len(split.left) == 1 else 'have'} no route")
    for module in repeated:
        layouts = [x for x in plan.layouts if x.module == module]
        count = sum(len(x.instances) for x in layouts)
        print(f"module {module}: {len(layouts)} layout(s) for {count} instance(s)")
        for layout in layouts:
            print(f"  {layout.name}: {', '.join(layout.instances)}")
            for instance, names in plan.unused(layout).items():
                print(f"    unused in {instance}: {', '.join(names)}")
    for warning in plan.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    print(f"{sum(not ft.inside for ft in plan.feedthroughs)} feedthrough(s)")
    if any(ft.registers for ft in plan.feedthroughs):
        print("registers add clock cycles, so the output does not behave exactly like the input: "
              "verify the output")
