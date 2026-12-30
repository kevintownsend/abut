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

## Install

`abut` needs Python 3.11 or later. This installs the latest `abut` from `main`, and
[pyslang](https://pypi.org/project/pyslang/), which it reads SystemVerilog with:

```sh
python3 -m venv abut-venv
abut-venv/bin/pip install git+https://github.com/kevintownsend/abut
```

To update it, add `--force-reinstall`, because pip does not replace an `abut` with the same
version number otherwise. To stay on one version, add `@` and a commit to the end of the
address.

If you build with Bazel, there is [a rule](docs/bazel.md) instead.

## Quick start

Try it on the example in this repository, with `abut` on your `PATH`:

```sh
git clone https://github.com/kevintownsend/abut
cd abut/examples/grid2x2
abut nets  -r routes.toml rtl/*.sv          # the nets between blocks
abut plan  -r routes.toml rtl/*.sv          # a_to_d: u_a -> u_b -> u_d
abut route -r routes.toml -o out rtl/*.sv   # writes the edited RTL to out/
```

For your own design, `abut` can read a file list (`-f`), and go on without the modules that you
have no source for. See [Giving abut your design](docs/sources.md).

Feedthroughs are plain wires, so the design behaves as before. For nets that take longer
than a clock cycle, they can have registers instead; see
[Registered feedthroughs](docs/architecture.md#registered-feedthroughs).

If a block's module has several instances, the routes file also says which of them
share one layout and which get their own copy; see
[examples/tile_row](examples/tile_row/routes.toml) and
[Repeated modules](docs/architecture.md#repeated-modules).

[examples/grid2x2/orfs](examples/grid2x2/orfs/README.md) sets the same design up as an
abutted floorplan for OpenROAD-flow-scripts, which builds it to GDS.

[examples/opentitan](examples/opentitan/README.md) tries `abut` on two much larger designs,
the OpenTitan chips Earl Grey and Darjeeling, and checks the result.

See [docs/](docs/README.md) for documentation and design decisions.

## Status

`abut` is new. Check its output before you rely on it, for example with an equivalence check
or your own simulations.

- When `abut` cannot handle something, it is meant to stop with an error, not write wrong
  RTL. [Current limits](docs/architecture.md#current-limits) lists what it cannot do yet.
- The routes file and the command line may still change. The [changelog](CHANGELOG.md) will
  say how.

If `abut` stops on your design or gets something wrong, please
[open an issue](https://github.com/kevintownsend/abut/issues), if possible with a small
example.

## Development

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/ruff check    # linter
.venv/bin/mypy          # type checker
.venv/bin/pytest        # tests
```

If [Verilator](https://verilator.org) 5 and a C++ compiler are installed, the tests also
lint the routed RTL and check that it simulates like the original; without Verilator
those tests are skipped.

## License

`abut` is under the [Apache License 2.0](LICENSE). Some files of the OpenROAD-flow-scripts
example are based on other projects, under the BSD 3-Clause License; see
[THIRD_PARTY_LICENSES](examples/grid2x2/orfs/THIRD_PARTY_LICENSES).
