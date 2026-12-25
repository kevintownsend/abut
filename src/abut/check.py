"""Check that a design obeys its floorplan: every net joins abutting blocks only."""

from __future__ import annotations

from dataclasses import dataclass

from .floorplan import Floorplan
from .model import Design
from .planner import check_placement, skip_reason


@dataclass(frozen=True)
class Violation:
    net: str
    driver: str
    sink: str

    def __str__(self) -> str:
        return f"net `{self.net}`: {self.driver} drives {self.sink}, which does not abut it"


def check_abutment(design: Design, floorplan: Floorplan) -> list[Violation]:
    check_placement(design, floorplan)
    graph = floorplan.adjacency()
    violations = []
    for name in sorted(design.nets):
        net = design.nets[name]
        if skip_reason(net):
            continue
        driver = net.drivers[0].instance
        for sink in net.sinks:
            if sink.instance != driver and not graph.has_edge(driver, sink.instance):
                violations.append(Violation(name, driver, sink.instance))
    return violations
