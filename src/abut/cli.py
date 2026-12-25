"""Command-line interface.

    abut plan  -f floorplan.toml rtl/*.sv            show the feedthroughs needed
    abut route -f floorplan.toml -o out/ rtl/*.sv    write the design with feedthroughs
    abut check -f floorplan.toml rtl/*.sv            check that every net abuts
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .check import check_abutment
from .errors import AbutError
from .floorplan import load_floorplan
from .frontend import load_design
from .planner import Plan, plan_feedthroughs
from .rewrite import rewrite, write_outputs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="abut", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("-f", "--floorplan", type=Path, required=True, help="floorplan TOML file")
        p.add_argument("--top", help="top module (default: `top` from the floorplan)")
        p.add_argument("sources", nargs="+", type=Path, help="SystemVerilog source files")

    add_common(sub.add_parser("plan", help="show the feedthroughs the design needs"))
    route = sub.add_parser("route", help="write the design with feedthroughs inserted")
    add_common(route)
    route.add_argument("-o", "--out", type=Path, required=True, help="output directory")
    add_common(sub.add_parser("check", help="check that every net joins abutting blocks"))

    args = parser.parse_args(argv)
    try:
        return _run(args)
    except AbutError as e:
        print(f"abut: error: {e}", file=sys.stderr)
        return 2


def _run(args: argparse.Namespace) -> int:
    floorplan = load_floorplan(args.floorplan)
    design = load_design(args.sources, args.top or floorplan.top)

    if args.command == "check":
        violations = check_abutment(design, floorplan)
        for v in violations:
            print(v)
        print(f"{len(violations)} violation(s)")
        return 1 if violations else 0

    plan = plan_feedthroughs(design, floorplan)
    _report(plan)
    if args.command == "route":
        for path in write_outputs(rewrite(design, plan), args.out):
            print(f"wrote {path}")
    return 0


def _report(plan: Plan) -> None:
    for route in plan.routes:
        for sink, path in route.paths.items():
            print(f"{route.net}: {' -> '.join(path)}")
    for ft in plan.feedthroughs:
        print(f"  feedthrough in {ft.instance} ({ft.module}): {ft.in_port} -> {ft.out_port}, "
              f"{ft.width} bit(s)")
    for net, reason in plan.skipped.items():
        print(f"skipped {net}: {reason}")
    print(f"{len(plan.feedthroughs)} feedthrough(s)")
