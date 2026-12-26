# abut
An open source eda tool for adding feedthroughs to SystemVerilog designs.

`abut` reads a SystemVerilog design and a routes file that says which blocks
each net should pass through. It adds the feedthrough ports to those blocks,
rewires the top module, and writes the edited RTL:

```toml
top = "top"

[[route]]
net = "a_to_d"
via = ["u_b"]
```

This is for designs whose blocks are placed edge to edge, or nearly so, with no room
between them for wiring. [Why abut blocks?](docs/why-abutment.md) explains the reasons,
and [Designing with abutted blocks](docs/design-flow.md) goes through the whole flow.

`abut` does not place blocks or choose paths. Taking them from open source
placement and pin assignment tools is a possible future addition.

## Quick start

Requires Python 3.14 or later.

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'

cd examples/grid2x2
../../.venv/bin/abut nets  -r routes.toml rtl/*.sv          # the nets between blocks
../../.venv/bin/abut plan  -r routes.toml rtl/*.sv          # a_to_d: u_a -> u_b -> u_d
../../.venv/bin/abut route -r routes.toml -o out rtl/*.sv   # writes the edited RTL to out/
```

Run the linter with `.venv/bin/ruff check`, the type checker with `.venv/bin/mypy` and the
tests with `.venv/bin/pytest`.
If [Verilator](https://verilator.org) 5 and a C++ compiler are installed, the tests also
lint the routed RTL and check that it simulates like the original; without Verilator
those tests are skipped.

Feedthroughs are plain wires, so the design behaves as before. For nets that take longer
than a clock cycle, they can have registers instead; see
[Registered feedthroughs](docs/architecture.md#registered-feedthroughs).

If a block's module has several instances, the routes file also says which of them
share one layout and which get their own copy; see
[examples/tile_row](examples/tile_row/routes.toml) and
[Repeated modules](docs/architecture.md#repeated-modules).

[examples/grid2x2/orfs](examples/grid2x2/orfs/README.md) sets the same design up as an
abutted floorplan for OpenROAD-flow-scripts, which builds it to GDS.

See [docs/](docs/README.md) for documentation and design decisions.
