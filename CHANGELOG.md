# Changelog

Until version 1.0, a new minor version (0.2, 0.3) may change the routes file or the command
line. Such changes are listed here.

## Not released yet

- `-f` and `-F` read a design from [file lists](docs/sources.md#file-lists), with the libraries
  they name.
- `--allow-missing-modules` accepts
  [modules without source](docs/sources.md#modules-without-source), such as memories.
- [`abut_route`](docs/bazel.md), a Bazel rule that adds feedthroughs as part of a build.
- `abut` is several times faster on large designs. The output is the same.

## 0.1.0 (2026-12-28)

The first release.

### Commands

- `abut nets` lists the nets between blocks, and notes connections that cannot take a
  feedthrough.
- `abut plan` shows the feedthroughs that a routes file needs.
- `abut route` writes the design with the feedthroughs added.

### What can be routed

- Vectors, enums and packed structs, or parts of them such as `bus[7:0]` and `req.valid`.
- Nets between blocks, and nets that touch the top module's ports.
- Nets that pass through plain `assign` lines.
- Ports that read bits from several drivers, where only some of the bits have a route.

### Feedthroughs

- They can have registers, for nets that take longer than a clock cycle. `abut` reports the
  added cycles, and checks that nets listed as `[[aligned]]` get the same number.
- They can go through blocks inside other blocks, if the outer block is used once.
- A block can read a net and also pass it on.
- For a module with several instances, the routes file says which of them share a layout.

[Current limits](docs/architecture.md#current-limits) lists what `abut` cannot do yet.
