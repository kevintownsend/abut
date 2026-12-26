from pathlib import Path

import pytest

from abut.frontend import load_design
from abut.planner import plan_feedthroughs
from abut.rewrite import rewrite, write_outputs
from abut.routes import parse_routes

REPO = Path(__file__).resolve().parent.parent
EXAMPLES = REPO / "examples"


def routes(*entries: dict, modules: tuple[dict, ...] = (),
           aligned: tuple[list[str], ...] = ()) -> dict:
    """The contents of a routes file for module `top`."""
    return {"top": "top", "route": list(entries), "module": list(modules),
            "aligned": [{"nets": nets} for nets in aligned]}


def route_to(sources: list[Path], routes: dict, out: Path):
    """Run the whole flow; return (plan, output files, design re-read from the output)."""
    spec = parse_routes(routes)
    design = load_design(sources, spec.top, open_instances=spec.wrappers())
    plan = plan_feedthroughs(design, spec)
    written = write_outputs(rewrite(design, plan), out)
    return plan, written, load_design(written, spec.top, open_instances=spec.wrappers())


def driver_of(design, net: str):
    (driver,) = design.nets[net].drivers
    return driver


def trace_to_source(design, instance: str, port: str) -> tuple[str, str]:
    """Follow a sink's net back through feedthroughs to the port that really drives it.

    A feedthrough is recognized by abut's port naming: ft_<net>_out is driven
    by ft_<net>_in of the same instance.
    """
    net = next(n for n in design.nets.values()
               if any(c.instance == instance and c.port == port for c in n.connections))
    driver = driver_of(design, net.name)
    while driver.port.startswith("ft_") and driver.port.endswith("_out"):
        in_port = driver.port[: -len("_out")] + "_in"
        upstream = next(n for n in design.nets.values()
                        if any(c.instance == driver.instance and c.port == in_port
                               for c in n.connections))
        driver = driver_of(design, upstream.name)
    return driver.instance, driver.port


@pytest.fixture
def write_sv(tmp_path):
    """Write SystemVerilog source files into a temporary directory."""
    src = tmp_path / "src"
    src.mkdir()

    def write(**files: str) -> list[Path]:
        paths = []
        for name, text in files.items():
            p = src / f"{name}.sv"
            p.write_text(text)
            paths.append(p)
        return paths

    return write


# Small modules for building test designs.
SOURCE = """
module source #(parameter int W = 1) (output logic [W-1:0] o);
    assign o = '1;
endmodule
"""
SINK = """
module sink #(parameter int W = 1) (input logic [W-1:0] i);
endmodule
"""
EMPTY = """
module empty ();
endmodule
"""
