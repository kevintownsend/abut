# 0007: Slices, struct fields and other parts of nets

- **Status:** Accepted, changed in part by [0012](0012-split-connections.md)
- **Date:** 2026-12-25

## Context

`abut` accepts only whole nets and constants in port connections. A slice (`bus[7:0]`),
a struct field (`req.valid`) or a concatenation (`{a, b}`) on any block in the top module
stops it, even on a net that no route mentions. Designs that split a bus between blocks
cannot be used at all.

The same check rejects a connection whose port has a slightly different type from the
net, such as an 8-bit net on a 16-bit port, or `logic` on a `signed` port. Because of
this, `abut` cannot read its own output after routing a `signed` net.

Width matters more with abutted blocks than elsewhere: every bit of a feedthrough takes
pins on two edges of a block and a track across it. A sink that needs 8 bits of a 512-bit
bus should not cost a 512-bit feedthrough.

In this record, a **part** of a net is a slice, bit, struct field or array element with
constant bounds, or several of these in a row, such as `req.data[3:0]`.

## Options considered

What a route can name:

- **Only whole nets,** with sinks that may read parts of them. The routes file does not
  change, but the feedthrough is always as wide as the net.
- **Whole nets, with `abut` narrowing the feedthrough** to the bits its sinks read. No
  waste and nothing to write. But a change to a sink would silently change the ports of
  the blocks on the way, and so their layouts.
- **Whole nets or parts of nets.** The user decides, as for everything else in the routes
  file.

How the output refers to the part after a feedthrough:

- **A net as wide as the part,** `logic [7:0] bus__ft_u_b`. Every sink's expression has to
  be translated: `bus[11:8]` becomes `bus__ft_u_b[3:0]`, and `req.valid` becomes
  `req__ft_u_b[7]`.
- **A net of the original type,** of which only the routed bits are used. Only the name
  changes: `bus[11:8]` becomes `bus__ft_u_b[11:8]`.

## Decision

A route names a whole net or a part of one, and the nets that `abut` adds have the
original net's type.

```toml
[[route]]
net = "bus[7:0]"
via = ["u_b"]

[[route]]
net = "req.valid"
via = ["u_b"]
```

For the first route, the top module becomes:

```systemverilog
logic [15:0] bus;
logic [15:0] bus__ft_u_b;    // only [7:0] is used

b u_b (.ft_bus_7_0_in(bus[7:0]), .ft_bus_7_0_out(bus__ft_u_b[7:0]), ...);
d u_d (.low(bus__ft_u_b[3:0]), ...);    // was bus[3:0]
```

- **Bounds in the routes file are numbers,** not parameters. `abut` compares the bits, not
  the text, so `bus[7:0]` matches a sink connected to `bus[W-1:0]` when `W` is 8.
- **The feedthrough's default name** joins the pieces with `_`: `bus_7_0`, `req_valid`. If
  that is taken, `abut` stops, and `feedthrough` gives another name.
- **The type is copied from the net's declaration.** `type(bus)` would be shorter, but
  Yosys, and so OpenROAD, does not accept it. `abut` stops if the declaration cannot be
  repeated: if a struct is declared by a macro, or an `enum` is written in place.

### Which sinks a route moves

A route moves the connections that read only bits it carries.

- `net = "bus"` moves every connection to `bus` or to a part of it.
- `net = "bus[7:0]"` moves connections to `bus[7:0]` and `bus[3:0]`. One to `bus[15:8]`
  stays as it is, even on the same sink.
- A connection to `bus[11:4]` has some of its bits on the route. If its instance is one of
  the route's sinks, `abut` stops. The user can widen the route or give `to`.
- In a concatenation each net is separate: a route for `a` turns `{a, b}` into
  `{a__ft_u_b, b}`.
- Two routes must not move the same connection.

All bits of a route must come from one output of one block. If blocks drive different
parts of a bus, each part needs its own route. A sink that reads the whole of such a bus
as `.p(bus)` cannot be rerouted, but `.p({bus[15:8], bus[7:0]})` can.

### Connections that are accepted

- **Parts and concatenations,** as inputs or outputs.
- **Different widths or signedness.** They still convert in the same way, because the new
  net has the same type.
- **Anything else on an input,** such as `a & b` or `bus[sel]`, counts as logic in the top
  module: accepted, but left on the original net. `abut nets` notes it, as it does now.
- **Interfaces** are still rejected, with a clearer message.

### Existing features

- **`abut nets`** lists the part that each sink reads, with its number of bits. This shows
  which part to route.
- **`[[aligned]]`** accepts parts, such as `["req.data", "req.valid"]`.
- **Passing through.** A block cannot read a net and also pass it on. This now applies to
  the bits: a block can read `bus[15:8]` and pass on `bus[7:0]`.
- **Unpacked arrays and structs** still cannot be routed whole, but an element or field
  with a packed type can: `mem[1]`.
- **Enum fields** could not be routed by themselves at first, only as part of a packed struct.
  They can [now](../architecture.md#enums).

### Parts that arrive in different cycles

Parts of one net can have different latencies: `req.data` may go through a register and
`req.valid` not. That is the user's choice, since slices of a bus may have nothing to do
with each other. But it is easy to do by mistake with a struct, so `abut plan` and
`abut route` warn when one instance reads both:

```
warning: u_d reads parts of `req` in different cycles: req.data after 1, req.valid after 0
```

The warning does not stop `abut`. Listing the parts under `[[aligned]]` does.

### Lint warnings

The bits of a new net that are not on the route are never driven or read. Verilator
reports them as `UNUSEDSIGNAL` with `-Wall`. `abut` adds no lint pragmas, which
would be specific to one tool. The names that `abut` adds make the warnings easy to
filter:

```
`verilator_config
lint_off -rule UNUSEDSIGNAL -file "*" -match "*__ft_*"
```

This does not hide a real mistake: a bit that is read but not driven is reported as
`UNDRIVEN` instead.

### Order of work

Each step is useful without the next:

1. Accept these connections on nets that are not routed.
2. Accept them on sinks of a routed net.
3. Routes for parts of nets.

## Consequences

- Designs that split buses between blocks can be used, and feedthroughs are only as wide
  as the user asks.
- The sinks' connections stay readable, and field names survive.
- The new nets have unused bits, which cause lint warnings but do not become wires in the
  layout.
- The model has to record which bits each connection uses. The checks for drivers, for
  sinks without a route and for blocks that read a net they pass on all have to work on
  bits instead of whole nets. This is the largest change to the planner so far.
- A route for a slice has to be edited if the bus is rearranged. If its bits no longer
  match what the sinks read, `abut` stops or leaves the sink where it is. `abut nets`
  shows the second case.
