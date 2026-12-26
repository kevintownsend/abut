"""Route random nets through random nested designs, and follow every net in the output.

The nets must still connect the same ports, and pass through the blocks the plan says.
"""

import itertools
import random
import re

import pytest

from abut.errors import AbutError
from abut.frontend import load_design
from abut.hierarchy import flatten, outer_connections
from abut.planner import plan_feedthroughs
from abut.rewrite import rewrite, write_outputs
from abut.routes import parse_routes

# What a random route may ask for that abut turns down.
EXPECTED_ERRORS = re.compile(
    "|".join((
        "come back into it", "would have to come back", "goes to nothing beyond",
        "is the net's driver", "it can leave a module only once", "by two paths",
        "must form a tree", "both as a whole and through blocks inside", "from both",
        "and no other, but", "must list the blocks there", "is inside .*, and .* is not",
        "more than one route goes to", "another route already goes to",
        "its routes ask for both",
        "would leave .* also on the way to", "no sinks to route to", "both use feedthrough",
    )))


class RandomDesign:
    """Blocks at several levels, where each block has one output that any block may read."""

    def __init__(self, seed: int):
        self.random = random.Random(seed)
        self.modules: list[str] = []
        self.blocks: list[str] = []
        self.wrappers: list[str] = []
        self.children: dict[str, list[str]] = {}
        self._grow("", 0)
        # Which blocks read each block's output. Every net has at least one reader.
        self.readers = {b: self.random.sample([x for x in self.blocks if x != b],
                                              self.random.randint(1, min(3, len(self.blocks) - 1)))
                        for b in self.blocks}
        self.text = "\n".join(self._module(path) for path in ["", *self.wrappers])
        self.text += "".join(self._block(b) for b in self.blocks)

    def _grow(self, path: str, depth: int) -> None:
        self.children[path] = []
        for i in range(self.random.randint(2, 4)):
            name = f"{path}.u_{i}" if path else f"u_{i}"
            self.children[path].append(name)
            if depth < 2 and self.random.random() < 0.4:
                self.wrappers.append(name)
                self._grow(name, depth + 1)
            else:
                self.blocks.append(name)

    @staticmethod
    def _name(path: str) -> str:
        return path.replace(".", "_") or "top"

    def _crossing(self, path: str) -> list[tuple[str, str]]:
        """The nets that go through the ports of an instance, with their directions."""
        def within(block: str) -> bool:
            return block == path or block.startswith(f"{path}.")
        found = []
        for source, readers in self.readers.items():
            if within(source):
                if path in self.blocks or not all(map(within, readers)):
                    found.append((source, "output"))
            elif any(map(within, readers)):
                found.append((source, "input"))
        return found

    def _module(self, path: str) -> str:
        ports = self._crossing(path) if path else []
        declared = [f"{d} logic [3:0] n_{self._name(s)}" for s, d in ports]
        lines = [f"module m_{self._name(path)} ({', '.join(declared)});"
                 if path else "module top ();"]
        inside = {s for child in self.children[path] for s, _ in self._crossing(child)}
        lines += [f"    logic [3:0] n_{self._name(s)};"
                  for s in sorted(inside - {s for s, _ in ports})]
        for child in self.children[path]:
            connections = ", ".join(f".n_{self._name(s)}(n_{self._name(s)})"
                                    for s, _ in self._crossing(child))
            lines.append(f"    m_{self._name(child)} {child.split('.')[-1]} ({connections});")
        return "\n".join([*lines, "endmodule\n"])

    def _block(self, path: str) -> str:
        ports = ", ".join(f"{d} logic [3:0] n_{self._name(s)}" for s, d in self._crossing(path))
        return f"module m_{self._name(path)} ({ports});\n" + "".join(
            f"    assign n_{self._name(s)} = 4'd1;\n"
            for s, d in self._crossing(path) if d == "output") + "endmodule\n"

    def net_name(self, source: str) -> str:
        """The name of a block's output where it is highest."""
        paths = [b.split(".")[:-1] for b in [source, *self.readers[source]]]
        common = []
        for parts in zip(*paths, strict=False):
            if len(set(parts)) > 1:
                break
            common.append(parts[0])
        return ".".join([*common, f"n_{self._name(source)}"])

    def _via(self, source: str, sink: str) -> list[str]:
        """Some blocks to pass through, mostly in an order that is possible."""
        def shared(a: str, b: str) -> int:
            """How many levels of wrappers two blocks have in common."""
            pairs = zip(a.split(".")[:-1], b.split("."), strict=False)
            return sum(1 for _ in itertools.takewhile(lambda p: p[0] == p[1], pairs))
        via: list[str] = []
        others = [b for b in [*self.blocks, *self.wrappers] if b not in (source, sink)]
        self.random.shuffle(others)
        for block in others[:self.random.randint(1, 5)]:
            if not any(x.startswith(f"{block}.") or block.startswith(f"{x}.")
                       for x in [*via, source, sink]):
                via.append(block)
        # First those near the source, last those near the sink.
        return sorted(via, key=lambda b: (shared(sink, b) - shared(source, b), b))

    def routes(self) -> list[dict]:
        """One or two routes for one net. Many are impossible."""
        source = self.random.choice(self.blocks)
        readers = self.random.sample(self.readers[source], len(self.readers[source]))
        routes = []
        for _ in range(self.random.randint(1, 2)):
            via = self._via(source, readers[-1] if readers else source)
            route = {"net": self.net_name(source), "via": via,
                     "registers": self.random.randint(0, 2)}
            if readers and self.random.random() < 0.7:
                route["to"] = [readers.pop()]
            if via:
                routes.append(route)
        return routes

    def spec(self, routes: list[dict]):
        used = sorted({block for route in routes for block in route["via"]})
        clocks = [{"name": f"m_{self._name(p)}", "clock": "clk"} for p in used]
        return parse_routes({"top": "top", "route": routes, "module": clocks})


def with_clocks(text: str) -> str:
    """Give every module a clock, so that any of them can have registers."""
    text = re.sub(r"(module m_\w+ \()", r"\1input logic clk, ", text)
    text = text.replace("module top ()", "module top (input logic clk)")
    text = re.sub(r"( u_\d+ \()", r"\1.clk(clk), ", text)
    return text.replace(", )", ")")


def follow(design, plan, instance: str, port: str) -> tuple[str, list[str], int]:
    """The block that drives an input, the blocks on the way, and the registers in them."""
    flat = flatten(design)
    way: list[str] = []
    cycles = 0
    net = next(n for n in flat.nets.values()
               if any((c.instance, c.port) == (instance, port) for c in n.sinks))
    while True:
        (driver,) = net.drivers
        if not driver.port.startswith("ft_"):
            return driver.instance, way[::-1], cycles
        way.append(driver.instance)
        assert len(way) < 50, "a loop"
        (ft,) = [f for f in plan.feedthroughs
                 if (f.instance, f.out_port) == (driver.instance, driver.port)]
        cycles += ft.registers
        # A wrapper with a wire in it is a block here, so look at its connection from outside.
        scope = next(s for s in design.scopes() if ft.instance in s.instances)
        name, at = next((n, scope) for n in scope.nets.values() for c in n.connections
                        if (c.instance, c.port) == (ft.instance, ft.in_port))
        while outer := outer_connections(at, name):
            name = next(n for n in at.parent.nets.values()
                        if any(c is outer[0] for c in n.connections))
            at = at.parent
        net = flat.nets[at.qualified(name.name)]


def check(seed: int, tmp_path) -> tuple[int, list[str]]:
    """Route one random design. Returns how many routes it has, and why others were impossible."""
    random_design = RandomDesign(seed)
    source = tmp_path / f"d{seed}.sv"
    source.write_text(with_clocks(random_design.text))
    design = load_design([source], "top", open_instances=random_design.wrappers)
    routes: list[dict] = []
    reasons = []
    for _ in range(12):
        more = random_design.routes()
        try:
            plan_feedthroughs(design, random_design.spec(routes + more))
            routes += more
        except AbutError as e:
            reasons.append(str(e))
    spec = random_design.spec(routes)
    plan = plan_feedthroughs(design, spec)
    written = write_outputs(rewrite(design, plan), tmp_path / "out")
    routed = load_design(written, "top", open_instances=random_design.wrappers)

    flat = flatten(design)
    for block, readers in random_design.readers.items():
        port = f"n_{block.replace('.', '_')}"
        net = flat.nets[random_design.net_name(block)]
        for reader in readers:
            driver, way, cycles = follow(routed, plan, reader, port)
            assert driver == block, (seed, reader, port)
            (sink,) = [c for c in net.sinks if c.instance == reader]
            (journey,) = plan.journeys_to(sink, sink.part)
            assert (list(journey.via), journey.cycles) == (way, cycles), (seed, reader, port)
    for route in plan.routes:
        for sink, path in route.paths.items():
            if sink in random_design.blocks:
                port = next(f"n_{b.replace('.', '_')}" for b in random_design.blocks
                            if random_design.net_name(b) == route.net)
                _, way, cycles = follow(routed, plan, sink, port)
                assert path[1:-1] == way, (seed, route.net, sink)
                assert route.latency[sink] == cycles
    for wanted in spec.routes:
        for sink in wanted.to or []:
            if sink not in wanted.via:
                port = "n_" + wanted.net.rpartition("n_")[2]
                assert follow(routed, plan, sink, port)[1] == wanted.via, (seed, sink)
    return len(routes), reasons


@pytest.mark.parametrize("start", range(0, 80, 20))
def test_random_routes(tmp_path, start):
    results = [check(seed, tmp_path) for seed in range(start, start + 20)]
    unexpected = [r for _, reasons in results for r in reasons if not EXPECTED_ERRORS.search(r)]
    assert not unexpected
    assert sum(count for count, _ in results) > 20
