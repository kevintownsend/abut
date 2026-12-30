"""Route the connections of two OpenTitan chips through other blocks, and check the result.

    python run.py                   both chips
    python run.py earlgrey --lint   one chip, and lint the output with Verilator

It downloads the RTL (about 22 MB) from GitHub first. See README.md for what it does and what
it found.
"""

import argparse
import json
import random
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from abut import filelist
from abut.connections import BlockConnection, block_connections
from abut.errors import AbutError
from abut.frontend import load_design
from abut.hierarchy import FlatConnection, flatten
from abut.model import Connection, Design
from abut.planner import plan_feedthroughs
from abut.rewrite import rewrite
from abut.routes import parse_routes

HERE = Path(__file__).resolve().parent
REPOSITORY = "https://github.com/lowRISC/opentitan"
REVISION = "33741b2936d0e9f2f9b5394cabd9daf6dc861fe0"  # December 25, 2026
CHIPS = ("earlgrey", "darjeeling")
# What the files in the lists include.
INCLUDED = ["/hw/**/*.svh", "/hw/ip/prim/rtl/prim_assert.sv", "/hw/ip/prim/rtl/prim_flop_macros.sv"]

PortBit = tuple[str, str, int]  # an instance, one of its ports, and a bit of that

# How abut writes a feedthrough without registers.
FEEDTHROUGH = re.compile(r"// abut: feedthrough for .*\n\s*assign (\w+) = (\w+);")


@dataclass
class Sources:
    """What to read a design from."""

    top: str
    open_modules: list[str]  # look at the blocks inside these, not at the modules themselves
    files: list[Path] = field(default_factory=list)
    include_dirs: list[Path] = field(default_factory=list)
    defines: list[str] = field(default_factory=list)

    def load(self) -> Design:
        return load_design(filelist.Sources(self.files, self.include_dirs, self.defines),
                           self.top, open_modules=self.open_modules)

    def moved_to(self, directory: Path) -> "Sources":
        """The same design as `abut route` wrote it, which is with all files in one directory."""
        return Sources(self.top, self.open_modules, [directory / f.name for f in self.files],
                       self.include_dirs, self.defines)


def chip_sources(chip: str, root: Path) -> Sources:
    # The blocks are in a module for each of the chip's two power domains.
    found = Sources(f"top_{chip}", [f"{chip}_pd_main", f"{chip}_pd_aon"])
    for line in (HERE / f"{chip}.f").read_text().splitlines():
        if line.startswith("+incdir+"):
            found.include_dirs.append(root / line.removeprefix("+incdir+"))
        elif line.startswith("+define+"):
            found.defines.append(line.removeprefix("+define+"))
        elif line and not line.startswith("//"):
            found.files.append(root / line)
    return found


def download(root: Path) -> None:
    """Get the files in the lists, and those they include, at one revision of OpenTitan."""
    def git(*args: str, **options: Any) -> str:
        return subprocess.run(["git", "-C", str(root), *args], check=True, text=True,
                              stdout=subprocess.PIPE, **options).stdout

    if (root / ".git").exists() and git("rev-parse", "HEAD").strip() == REVISION:
        return
    print(f"downloading OpenTitan's RTL to {root}", flush=True)
    root.mkdir(parents=True, exist_ok=True)
    wanted = {str(f) for chip in CHIPS for f in chip_sources(chip, Path("/")).files}
    git("init", "--quiet")
    git("sparse-checkout", "set", "--no-cone", "--stdin",
        input="\n".join([*sorted(wanted), *INCLUDED, "/LICENSE"]))
    git("config", "remote.origin.url", REPOSITORY)
    git("fetch", "--quiet", "--depth=1", "--filter=blob:none", "origin", REVISION)
    git("checkout", "--quiet", "FETCH_HEAD")


def random_routes(design: Design, seed: int) -> list[BlockConnection]:
    """Every connection between blocks, sent through a third block near its sink.

    There is no floorplan to say which block that should be, so it is a random one.
    """
    connections = block_connections(design)
    neighbors: dict[str, set[str]] = {}
    for c in connections:
        for block in (c.driver, c.sink):
            neighbors.setdefault(block.rpartition(".")[0], set()).add(block)
    choose = random.Random(seed).choice
    return [replace(c, via=(choose(sorted(neighbors[c.sink.rpartition(".")[0]]
                                          - {c.driver, c.sink})),))
            for c in sorted(connections, key=lambda c: (c.net, c.sink))]


def routes_file(design: Design, routes: list[BlockConnection]) -> dict[str, Any]:
    """The contents of a routes file. Blocks that share a module get a layout of their own."""
    modules = {name: i.module for scope in design.scopes() for name, i in scope.instances.items()}
    used = Counter(modules.values())
    crossed = {modules[block] for r in routes for block in r.via}
    return {"top": design.top,
            "module": [{"name": m, "layout": "unique"} for m in sorted(crossed) if used[m] > 1],
            "route": [{"net": r.net, "via": list(r.via), "to": [r.sink]} for r in routes]}


def write_toml(contents: dict[str, Any], path: Path) -> None:
    lines = [f"top = {json.dumps(contents['top'])}"]
    for table in ("module", "route"):
        for entry in contents[table]:
            lines += ["", f"[[{table}]]"]
            lines += [f"{key} = {json.dumps(value)}" for key, value in entry.items()]
    path.write_text("\n".join(lines) + "\n")


def failure(design: Design, route: BlockConnection) -> str | None:
    """Why abut cannot do a route, tried with no other routes."""
    try:
        rewrite(design, plan_feedthroughs(design, parse_routes(routes_file(design, [route]))))
    except AbutError as e:
        return str(e)
    return None


def compatible(design: Design, routes: list[BlockConnection]) -> list[BlockConnection]:
    """As many of the routes as go together in one design.

    Random routes get in each other's way: two for the same net can meet again in one block.
    """
    kept: list[BlockConnection] = []

    def add(batch: list[BlockConnection]) -> None:
        try:
            plan_feedthroughs(design, parse_routes(routes_file(design, kept + batch)))
        except AbutError:
            if len(batch) > 1:
                add(batch[:len(batch) // 2])
                add(batch[len(batch) // 2:])
        else:
            kept.extend(batch)

    for i in range(0, len(routes), 16):
        add(routes[i:i + 16])
    return kept


@dataclass(frozen=True)
class Source:
    """Where a bit comes from."""

    port: PortBit | None  # None if it is not from one bit of one port
    via: tuple[str, ...]  # the blocks whose feedthroughs it passes through


def trace(design: Design) -> dict[PortBit, Source]:
    """Follow every input bit of every block to the bit that drives it.

    Feedthroughs are followed by the text of the RTL, not by what abut planned.
    """
    flat = flatten(design)
    drivers: dict[PortBit, PortBit | None] = {}
    for net in flat.nets.values():
        outputs: dict[int, list[PortBit | None]] = {}
        for c in net.drivers:
            for bit, port_bit in _bits(c):
                outputs.setdefault(bit, []).append(port_bit)
        for c in net.sinks:
            for bit, port_bit in _bits(c):
                if port_bit:
                    found = outputs.get(bit, [])
                    drivers[port_bit] = found[0] if len(found) == 1 else None

    # For each block, its feedthroughs: from output port to input port.
    texts = {name: m.file.read_bytes()[m.start:m.end].decode()
             for name, m in flat.modules.items() if m.file}
    added = {name: dict(FEEDTHROUGH.findall(text)) for name, text in texts.items()}
    passes = {name: added.get(i.module, {}) for name, i in flat.instances.items()}

    def follow(port_bit: PortBit) -> Source:
        via: list[str] = []
        driver = drivers[port_bit]
        while driver and driver[1] in passes.get(driver[0], {}):
            block, port, bit = driver
            via.insert(0, block)
            driver = drivers[block, passes[block][port], bit]
        return Source(driver, tuple(via))

    # A block that reads a net and passes it on does so from a port it had already.
    return {(block, port, bit): follow((block, port, bit)) for block, port, bit in drivers
            if not (port.startswith("ft_") and port in passes.get(block, {}).values())}


def _bits(c: Connection) -> Iterator[tuple[int, PortBit | None]]:
    """Each bit that a connection has of a flattened net, with the bit of the port."""
    assert isinstance(c, FlatConnection)
    for bit in range(c.part.low, c.part.end):
        if c.source.port_low is None:
            yield bit, None
        else:
            there = bit - c.shift - c.source.part.low + c.source.port_low
            yield bit, (c.instance, c.port, there)


@dataclass
class Comparison:
    """How the blocks are connected after routing, compared with before."""

    traced: int  # input bits that come from one bit of one port
    untraced: int  # the others: from logic, a constant or several drivers, or from nothing
    moved: int  # the bits that go through a feedthrough now
    wrong: list[str]


def compare(before: Design, after: Design, routes: list[BlockConnection]) -> Comparison:
    old, new = trace(before), trace(after)
    wrong = [f"{bit} is in only one of the designs" for bit in old.keys() ^ new.keys()]
    wrong += [f"{bit} came from {old[bit].port} and now comes from {new[bit].port}"
              for bit in old.keys() & new.keys() if old[bit].port != new[bit].port]
    ways: dict[str, set[tuple[str, ...]]] = {}
    for (block, _, _), source in new.items():
        ways.setdefault(block, set()).add(source.via)
    wrong += [f"{r.net} does not reach {r.sink} through {r.via[0]}" for r in routes
              if r.via not in ways.get(r.sink, ())]
    traced = sum(source.port is not None for source in new.values())
    return Comparison(traced, len(new) - traced, sum(bool(s.via) for s in new.values()), wrong)


def lint_errors(sources: Sources) -> int:
    """How many errors Verilator finds. Warnings, which the original has too, are left out."""
    result = subprocess.run(
        ["verilator", "--lint-only", "-Wno-fatal", "-Wno-lint", "-Wno-style",
         "--max-num-width", "1000000", "--top-module", sources.top,
         *(f"+incdir+{d}" for d in sources.include_dirs),
         *(f"+define+{d}" for d in sources.defines), *map(str, sources.files)],
        capture_output=True, text=True, check=False)
    errors = [line for line in result.stderr.splitlines() if line.startswith("%Error")]
    print("\n".join(errors[:10]), end="\n" if errors else "")
    return len(errors) or result.returncode


def study(sources: Sources, work: Path, seed: int = 1, lint: bool = False) -> dict[str, Any]:
    """Try the routes one by one, then many together, and check what abut writes."""
    def say(text: str) -> None:
        print(f"{sources.top}: {text}", flush=True)

    work.mkdir(parents=True, exist_ok=True)
    design = sources.load()
    routes = random_routes(design, seed)
    say(f"trying {len(routes)} routes one by one")
    # Only routes that start at the same block can get in each other's way.
    by_driver: dict[str, list[BlockConnection]] = {}
    for route in routes:
        if error := failure(design, route):
            say(f"  {error}")
        else:
            by_driver.setdefault(route.driver, []).append(route)
    possible = sum(map(len, by_driver.values()))
    together = [r for group in by_driver.values() for r in compatible(design, group)]
    say(f"{len(together)} of them go together")

    write_toml(routes_file(design, together), work / "routes.toml")
    out = work / "out"
    shutil.rmtree(out, ignore_errors=True)
    command = [sys.executable, "-c", "from abut.cli import main; raise SystemExit(main())", "route",
               "-r", str(work / "routes.toml"), "-o", str(out),
               *(f"-I{d}" for d in sources.include_dirs), *(f"-D{d}" for d in sources.defines),
               *map(str, sources.files)]
    start = time.monotonic()
    with (work / "abut.log").open("w") as log:
        subprocess.run(command, check=True, stdout=log)
    seconds = time.monotonic() - start
    say(f"abut route took {seconds:.1f} s; comparing its output with the original")

    result = compare(design, sources.moved_to(out).load(), together)
    for problem in result.wrong[:10]:
        say(f"  WRONG: {problem}")
    results: dict[str, Any] = {
        "Connections between blocks": len(routes),
        "Can go through another block": possible,
        "Routes in one design": len(together),
        "Seconds for `abut route`": round(seconds, 1),
        "Input bits that go through a feedthrough": result.moved,
        "Input bits traced": result.traced,
        "Input bits that cannot be traced": result.untraced,
        "Wrong connections": len(result.wrong),
    }
    if lint:
        say("linting the output")
        results["Verilator errors"] = lint_errors(sources.moved_to(out))
    return results


def print_table(results: dict[str, dict[str, Any]]) -> None:
    print("\n| |", " | ".join(results), "|")
    print("| --- |", " | ".join("---:" for _ in results), "|")
    for row in next(iter(results.values())):
        cells = (f"{r[row]:,}" for r in results.values())
        print(f"| {row} |", " | ".join(cells), "|")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("chips", nargs="*", metavar="CHIP", default=CHIPS,
                        help=f"{' or '.join(CHIPS)} (default: both)")
    parser.add_argument("--work", type=Path, default=HERE.parents[1] / "build/opentitan",
                        help="directory for the download and the output (default: %(default)s)")
    parser.add_argument("--seed", type=int, default=1, help="for the random choice of blocks")
    parser.add_argument("--lint", action="store_true", help="lint the output with Verilator")
    args = parser.parse_args()
    if unknown := set(args.chips) - set(CHIPS):
        parser.error(f"unknown chip: {', '.join(sorted(unknown))}")
    work = args.work.resolve()
    download(work / "rtl")
    results = {chip: study(chip_sources(chip, work / "rtl"), work / chip,
                           args.seed, args.lint) for chip in args.chips}
    print_table(results)
    failed = any(r["Wrong connections"] or r.get("Verilator errors") for r in results.values())
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
