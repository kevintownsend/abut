"""Route random nets through random nested designs, and follow every net in the output.

The nets must still connect the same ports, and pass through the blocks the plan says.
"""

import itertools
import random
import re

import pytest

from abut.errors import AbutError
from abut.frontend import load_design
from abut.hierarchy import flatten, origins
from abut.parts import Part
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
        "would leave .* also on the way to", "all of them need the same route",
        "so they cannot take different paths", "must connect to exactly",
        "is joined from several nets inside",
        "also connects to other bits", "reads a part of it there",
        "no sinks to route to", "both use feedthrough", "both take some of the same bits",
        "has some of the same bits; name the same bits in both",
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
        self.net_names: dict[str, str] = {}
        # Which blocks read each block's output. Every net has at least one reader.
        self.readers = {b: self.random.sample([x for x in self.blocks if x != b],
                                              self.random.randint(1, min(3, len(self.blocks) - 1)))
                        for b in self.blocks}
        # Some blocks read only half of a net, at this bit. Wrappers always take all of it.
        self.halves = {(s, r): self.random.choice((0, 2))
                       for s, readers in self.readers.items() for r in readers
                       if self.random.random() < 0.3}
        # Nets that leave every wrapper around their driver, also if nothing outside reads them.
        self.exported = {b for b in self.blocks if self.random.random() < 0.2}
        self.enums = {b for b in self.blocks if self.random.random() < 0.4}
        self.text = "typedef enum logic [3:0] {ZERO, ONE} e_t;\n"
        self.text += "\n".join(self._module(path) for path in ["", *self.wrappers])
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

    def _type(self, source: str) -> str:
        return "e_t" if source in self.enums else "logic [3:0]"

    def _crossing(self, path: str) -> list[tuple[str, str]]:
        """The nets that go through the ports of an instance, with their directions."""
        def within(block: str) -> bool:
            return block == path or block.startswith(f"{path}.")
        found = []
        for source, readers in self.readers.items():
            if within(source):
                if (path in self.blocks or source in self.exported
                        or not all(map(within, readers))):
                    found.append((source, "output"))
            elif any(map(within, readers)):
                found.append((source, "input"))
        return found

    def _module(self, path: str) -> str:
        ports = self._crossing(path) if path else []
        declared = [f"{d} {self._type(s)} n_{self._name(s)}" for s, d in ports]
        lines = [f"module m_{self._name(path)} ({', '.join(declared)});"
                 if path else "module top ();"]
        inside = {s for child in self.children[path] for s, _ in self._crossing(child)}
        lines += [f"    {self._type(s)} n_{self._name(s)};"
                  for s in sorted(inside - {s for s, _ in ports})]
        # The names each net has here. Its driver gets the first one.
        names = {s: [f"n_{self._name(s)}"] for s in sorted(inside)}
        for s, found in names.items():
            if (s, "input") not in ports and self.random.random() < 0.2:
                found.insert(0, f"d_{self._name(s)}")
                lines += self._assign(found[1], found[0])
                lines.insert(1, f"    {self._type(s)} {found[0]};")
        connected = []
        for child in self.children[path]:
            connections = []
            for s, direction in self._crossing(child):
                found = names[s]
                name = found[0]
                if direction == "input":
                    name = self.random.choice(found)
                    if self.random.random() < 0.3:
                        copy = f"c{len(found)}_{self._name(s)}"
                        lines.insert(1, f"    {self._type(s)} {copy};")
                        lines += self._assign(copy, name)
                        found.append(copy)
                        name = copy
                if (s, child) in self.halves:
                    low = self.halves[s, child]
                    name += f"[{low + 1}:{low}]"
                connections.append(f".n_{self._name(s)}({name})")
            connected.append(f"    m_{self._name(child)} {child.split('.')[-1]} "
                             f"({', '.join(connections)});")
        lines += connected
        return "\n".join([*lines, "endmodule\n"])

    def _assign(self, copy: str, source: str) -> list[str]:
        if self.random.random() < 0.1:
            return [f"    assign {copy}[1:0] = {source}[1:0];",
                    f"    assign {copy}[3:2] = {source}[3:2];"]
        if self.random.random() < 0.1:
            return [f"    logic [1:0] pad_{copy};",
                    f"    assign {{pad_{copy}, {copy}}} = {{2'd2, {source}}};"]
        return [f"    assign {copy} = {source};"]

    def _block(self, path: str) -> str:
        ports = ", ".join(
            f"{d} {'logic [1:0]' if (s, path) in self.halves else self._type(s)} n_{self._name(s)}"
            for s, d in self._crossing(path))
        one = "4'd1"
        return f"module m_{self._name(path)} ({ports});\n" + "".join(
            f"    assign n_{self._name(s)} = {'ONE' if s in self.enums else one};\n"
            for s, d in self._crossing(path) if d == "output") + "endmodule\n"

    def find_names(self, design) -> None:
        """Look up what the routes file calls each block's output."""
        for name, net in flatten(design).nets.items():
            for driver in net.drivers:
                self.net_names[driver.instance] = name

    def net_name(self, source: str) -> str:
        return self.net_names[source]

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
        select = ""
        if self.random.random() < 0.4:
            low = self.random.choice((0, 2))
            select = f"[{low + 1}:{low}]"
            readers = [r for r in readers if self.halves.get((source, r), low) == low]
        for _ in range(self.random.randint(1, 2)):
            via = self._via(source, readers[-1] if readers else source)
            if select and readers and self.random.random() < 0.6:  # stay in the sink's wrapper
                around = readers[-1].rpartition(".")[0]
                near = [b for b in self.children[around]
                        if b in self.blocks and b not in (source, readers[-1])]
                via = self.random.sample(near, min(len(near), self.random.randint(1, 2)))
            route = {"net": self.net_name(source) + select, "via": via,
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


def port_bit(connection, bit: int) -> int:
    """The bit of its port that connects to a bit of a flattened net."""
    return bit - connection.shift - connection.source.part.low + connection.source.port_low


def follow(design, plan, instance: str, port: str, bit: int) -> tuple[str, int, list[str], int]:
    """The block and its bit that drive an input, the blocks on the way, and their registers."""
    flat = flatten(design)
    way: list[str] = []
    cycles = 0
    ((net, at),) = [(n, at) for n in flat.nets.values() for c in n.sinks
                    if (c.instance, c.port) == (instance, port)
                    for at in range(c.part.low, c.part.end) if port_bit(c, at) == bit]
    while True:
        (driver,) = [d for d in net.drivers if d.part.low <= at < d.part.end]
        bit = port_bit(driver, at)
        if not driver.port.startswith("ft_"):
            return driver.instance, bit, way[::-1], cycles
        way.append(driver.instance)
        assert len(way) < 50, "a loop"
        (ft,) = [f for f in plan.feedthroughs
                 if (f.instance, f.out_port) == (driver.instance, driver.port)]
        cycles += ft.registers
        # A wrapper with a wire in it is a block here, so look at its connection from outside.
        scope = next(s for s in design.scopes() if ft.instance in s.instances)
        ((inner, low),) = [(n, c.part.low + bit - c.port_low) for n in scope.nets.values()
                           for c in n.connections
                           if (c.instance, c.port) == (ft.instance, ft.in_port)
                           and c.port_low <= bit < c.port_low + c.part.width]
        (found,) = origins(scope, inner, Part(low, 1))
        net, at = flat.nets[found.scope.qualified(found.net.name)], found.part.low


def check(seed: int, tmp_path) -> tuple[int, list[str]]:
    """Route one random design. Returns how many routes it has, and why others were impossible."""
    random_design = RandomDesign(seed)
    source = tmp_path / f"d{seed}.sv"
    source.write_text(with_clocks(random_design.text))
    design = load_design([source], "top", open_instances=random_design.wrappers)
    random_design.find_names(design)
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
    blocks = {random_design.net_name(b): b for b in random_design.blocks}

    def split(net: str) -> tuple[str, list[int]]:
        """The block that drives what a route names, and one bit of each half of it."""
        name, _, select = net.partition("[")
        return blocks[name], [int(select[2])] if select else [0, 2]

    def follow_to(block: str, reader: str, bit: int) -> tuple[list[str], int]:
        """How a bit of a block's output reaches a reader, which must be the right bit."""
        port = f"n_{block.replace('.', '_')}"
        low = random_design.halves.get((block, reader), 0)
        driver, found, way, cycles = follow(routed, plan, reader, port, bit - low)
        assert (driver, found) == (block, bit), (seed, reader, port)
        return way, cycles

    for block, readers in random_design.readers.items():
        net = flat.nets[random_design.net_name(block)]
        for reader in readers:
            half = random_design.halves.get((block, reader))
            for bit in [0, 1, 2, 3] if half is None else [half, half + 1]:
                way, cycles = follow_to(block, reader, bit)
                journeys = [j for c in net.sinks if c.instance == reader
                            for j in plan.journeys_to(c, c.part)
                            if j.part.low <= bit < j.part.end]
                assert {(j.via, j.cycles) for j in journeys} == {(tuple(way), cycles)}, (
                    seed, reader, block, bit)
    for route in plan.routes:
        block, bits = split(route.net)
        for sink, path in route.paths.items():
            if sink in random_design.blocks:
                for bit in bits:
                    if bit == random_design.halves.get((block, sink), bit):
                        way, cycles = follow_to(block, sink, bit)
                        assert path[1:-1] == way, (seed, route.net, sink)
                        assert route.latency[sink] == cycles
    for wanted in spec.routes:
        block, bits = split(wanted.net)
        for sink in wanted.to or []:
            for bit in bits if sink not in wanted.via else []:
                if bit == random_design.halves.get((block, sink), bit):
                    assert follow_to(block, sink, bit)[0] == wanted.via, (seed, sink)
    return len(routes), reasons


@pytest.mark.parametrize("start", range(0, 80, 20))
def test_random_routes(tmp_path, start):
    results = [check(seed, tmp_path) for seed in range(start, start + 20)]
    unexpected = [r for _, reasons in results for r in reasons if not EXPECTED_ERRORS.search(r)]
    assert not unexpected
    assert sum(count for count, _ in results) > 20
