# abut
An open source eda tool for organizing feedthroughs for abutment-based floorplaning.

`abut` reads a SystemVerilog design and a floorplan that says where each block
sits. Where a net connects two blocks that do not share an edge, it routes the
net through the blocks in between by adding feedthrough ports to them, and
writes the edited RTL.

## Quick start

Requires Python 3.11 or later.

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'

cd examples/grid2x2
../../.venv/bin/abut check -f floorplan.toml rtl/*.sv          # 1 violation: u_a -> u_d
../../.venv/bin/abut route -f floorplan.toml -o out rtl/*.sv   # a_to_d: u_a -> u_b -> u_d
../../.venv/bin/abut check -f floorplan.toml out/*.sv          # 0 violations
```

Run the tests with `.venv/bin/pytest`. If [Verilator](https://verilator.org) 5
and a C++ compiler are installed, they also lint the routed RTL and check that it
simulates like the original; without Verilator those tests are skipped.

See [docs/](docs/README.md) for documentation and design decisions.
