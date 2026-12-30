# Architecture

`abut` is a pipeline of four stages. Each stage reads the output of the one
before it, and only the frontend knows about pyslang.

```
 SystemVerilog ──► frontend ──► Design ─┐
                                        ├─► planner ──► Plan ──► rewriter ──► SystemVerilog
 routes.toml ────► routes ────► Routes ─┘
```

| Stage | Module | Does |
| ----- | ------ | ---- |
| Frontend | `frontend.py`, `filelist.py` | Reads file lists. Parses and elaborates the sources with pyslang and builds the `Design` model (`model.py`): the instances and nets of the top module and of each wrapper that is opened, and the source location of everything the rewriter may edit. |
| Routes | `routes.py` | Reads the routes file: which blocks each net passes through. |
| Planner | `planner.py` | Checks the routes against the design and turns them into feedthroughs and reconnections. It changes nothing. |
| Rewriter | `rewrite.py` | Applies the plan as text edits to the original files. |

`abut nets` stops before the rewriter. It lists the connections between blocks
(`connections.py`), and their routes if there is a routes file. It notes what it leaves out:
connections through logic in the top module, blocks in generate blocks or without source, and
`inout`s. It also
notes which connections cannot take a feedthrough, or only in some blocks.

`hierarchy.py` follows nets through the ports of wrappers. `abut nets`, and the planner's
checks of clocks and latency, use it to see the blocks at all levels as if they were in one
module.

`abut` does not place blocks or choose paths; see
[decision 0003](decisions/0003-routes-file.md).

## What a feedthrough is in the RTL

For net `a_to_d` from `u_a` to `u_d` through `u_b` (module `b`):

- Module `b` gets `input ft_a_to_d_in`, `output ft_a_to_d_out` and
  `assign ft_a_to_d_out = ft_a_to_d_in;`.
- The top module gets a new net `a_to_d__ft_u_b`.
- `u_b` connects `.ft_a_to_d_in(a_to_d), .ft_a_to_d_out(a_to_d__ft_u_b)`.
- `u_d`'s connection moves from `a_to_d` to `a_to_d__ft_u_b`.

The routes of a net with several sinks form a tree, so a block that several of
them pass through gets one feedthrough, not one per sink.

If `u_b` also reads the net, at its port `p`, the feedthrough continues that port: `b` gets
only `ft_a_to_d_out` and `assign ft_a_to_d_out = p;`. Its connection to `p` is where the
route arrives ([decision 0009](decisions/0009-read-and-pass-on.md)).

A route can give its feedthroughs another name than the net's, with
`feedthrough = "east0"`. The ports are then `ft_east0_in` and `ft_east0_out`. The name
applies to every block in `via`, except those that give their own:

```toml
[[route]]
net = "x"
via = ["u_t0", { instance = "u_t1", feedthrough = "north0" }]
feedthrough = "east0"    # in u_t0
```

## Registered feedthroughs

A route can put registers in its feedthroughs, for nets that cannot reach their sink in
one clock cycle ([decision 0006](decisions/0006-registered-feedthroughs.md)):

```toml
[[module]]
name = "b"
clock = "clk"        # the port of b that clocks the registers

[[route]]
net = "a_to_d"
via = ["u_b", { instance = "u_c", registers = 2 }]
registers = 1        # in u_b

[[aligned]]
nets = ["a_to_d", "a_to_d_valid"]
```

- **This changes the design's behavior.** The signal arrives a cycle later for each
  register on its route. `abut plan` and `abut route` report how many cycles each sink
  is delayed.
- `[[aligned]]` lists nets that belong together. Wherever an instance reads more than one
  of them, or more than one is an output of the top module, `abut` stops if they are not delayed by the same number of cycles.
- The registers use the rising edge and have no reset.
- Feedthroughs of the same name in a shared layout have the same number of registers.

## Parts of nets

A route can name a part of a net: a slice, a bit, a struct field or an array element
([decision 0007](decisions/0007-parts-of-nets.md)).

```toml
[[route]]
net = "bus[7:0]"
via = ["u_b"]

[[route]]
net = "req.valid"
via = ["u_b"]
```

- The feedthrough is only as wide as the part. It is named after it: `ft_bus_7_0_in`.
- The route moves every connection that reads bits of that part, such as `bus[3:0]`. If one
  reads other bits too, it is split ([see below](#ports-that-read-bits-from-several-drivers)).
- The new net has the type of the original, and sinks keep their selects: `bus[3:0]`
  becomes `bus__ft_u_b[3:0]`. The other bits of the new net are unused, which some lint
  tools report. Verilator can filter these warnings by name, without hiding bits that are
  read but not driven:

  ```
  `verilator_config
  lint_off -rule UNUSEDSIGNAL -file "*" -match "*__ft_*"
  ```

- `abut` warns if a block reads parts of one net in different cycles, because only some of
  them have registers. To make it stop instead, list the parts under `[[aligned]]`.

`parts.py` compares parts by their bits, so `bus[W-1:0]` in the RTL matches `bus[7:0]` in
the routes file when `W` is 8.

## Ports that read bits from several drivers

If a route carries only some of the bits that a connection reads, the connection becomes a
concatenation ([decision 0012](decisions/0012-split-connections.md)). With `alerts[1]` routed
through `u_f`:

```systemverilog
handler u_h (.alerts({alerts[2], alerts__ft_u_f[1], alerts[0]}));    // was .alerts(alerts)
```

- Bits without a route stay on the original net. `abut plan` lists them, as in
  `u_h.alerts: alerts[0], alerts[2] have no route`, so that a forgotten part of a bus shows.
- Several routes can go to one port, if they carry different bits.
- Neighboring bits on the same net stay together. If the line gets too long, each piece has a
  line of its own.
- This also applies to connections to wrappers and to plain assigns.
- The selects have numbers, also where the original had parameters. The output is only right
  for the parameters that `abut` saw, as for the widths of the feedthroughs.

`_split_connections` in the planner puts the routes of a connection together after all nets are
planned, and the rewriter replaces the whole connection.

## Enums

Feedthrough ports are plain vectors, whatever the type of the net. SystemVerilog converts an
enum to a vector by itself, but not back. So where a feedthrough drives an enum, the rewriter
puts the net in a concatenation, which takes plain bits:

```systemverilog
p::state_t state__ft_u_b;

b u_b (.ft_state_in(state), .ft_state_out({state__ft_u_b}), ...);
d u_d (.state(state__ft_u_b), ...);
```

- The new net is still an enum, so the blocks that read it connect as before. This needs no
  type name, and also works for an enum field: `{req__ft_u_b.state}`.
- Inside a wrapper, a block can read a net where it leaves by the wrapper's new output, which
  is a plain vector. Only there the rewriter writes a cast: `.state(p::state_t'(ft_state_out))`.

## Top-level ports

A route can start at an input port of the top module or end at an output port
([decision 0008](decisions/0008-top-level-ports.md)). The top module's own ports do not
change.

- **Inputs** work like any other net, with the port in place of the driver.
- **For outputs, the driver moves.** The port's name cannot change, so the last feedthrough
  drives it, and the block that drove it moves to a new net, `stat_o__ft_u_inner`. Blocks
  that read the net and have no route move with the driver.
- `to` names an output port by the name of its net. Without `to`, a route goes to the port
  and to every block that reads the net.
- An output's name now refers to the end of the path. Look for the driver's end under the
  new name in constraints and testbenches.

In the model, a port is a connection of its net like those of the blocks, with `PORT` in
place of an instance.

## Nets joined by assigns

An `assign` that only gives bits another name, such as `assign c_in[7:0] = a_data;`, does not
end a net ([decision 0011](decisions/0011-plain-assigns.md)).

- The frontend records it as a `Copy`, with a connection on the net it reads and one on each
  net it drives. Constants can fill other bits, as in `assign irq = {irq_b, irq_a, 1'b0};`.
  Anything else is logic: operators, delays, or sides with
  different widths.
- The route uses the driver's name for the net. The rewriter changes only what the `assign`
  reads, to `a_data__ft_u_b`.
- Everything that reads the copy moves with it, so a route has to go to all of it, by the same
  path. If logic reads the copy, `abut` stops. None of this matters if the `assign` does not
  change, because the route has no blocks before it.
- An output port joined to its driver this way keeps that `assign`, so the driver does not
  move. `to` names the port.

## Blocks inside other blocks

A route can go through blocks inside a **wrapper**, a module that is itself made of blocks
([decision 0010](decisions/0010-nested-blocks.md)). It names them by their path:

```toml
[[route]]
net = "data"
via = ["u_cl.u_l", "u_cl.u_r"]
```

- The planner splits the route into one piece for each module. In the top module, `u_cl` gets
  `ft_data_in` and `ft_data_out`, like any block. Inside it, they are not joined by an
  `assign`: the piece there goes from one to the other, through `u_l` and `u_r`.
- If the wrapper already has a port for the net, the route uses that instead of a new one.
- A net has the name it has where it is highest. One that stays in the wrapper is written
  `u_cl.q`.
- A wrapper's port can take more bits than the route carries, such as a whole struct when the
  route is for `req.state`. The connection to it stays as it is if the route only goes through
  blocks in the wrapper, and is split if it goes through one outside it on the way there.
- Blocks in the wrapper that read the net, and are on no route, get it where it enters. The
  report lists them if that is after another block.
- A net leaves the wrapper that drives it by one port. If a route takes it through another
  block first, everything outside that reads it needs a route that does the same.

A wrapper is only opened if the routes file names something in it, or for `abut nets --open`.

## Repeated modules

Adding a feedthrough to a module changes all its instances. If a module has several,
a `[[module]]` entry in the routes file says which of them share a layout
([decision 0005](decisions/0005-repeated-modules.md)):

```toml
[[module]]
name = "tile"
layout = "shared"    # one module for all instances
# layout = "unique"  # one copy per instance, named tile__<instance>
# groups = [         # one module per group, named after the group
#     { name = "tile_edge", instances = ["u_t0", "u_t3"] },
#     { name = "tile_mid",  instances = ["u_t1", "u_t2"] },
# ]
```

- A group's module has every feedthrough that any of its instances needs. Where an
  instance does not use one, its input is tied to 0 and its output is left open.
- Different nets can use the same named feedthrough in different instances, so that
  the module needs fewer. Only do this if the nets cross the block between the same
  sides; `abut` cannot check that.
- A feedthrough that continues a port of the module does so in every instance. If only some
  instances read the net, give it another name in the others.
- Copies follow the original module in the same file. Verilator's `-Wall` reports
  them (`DECLFILENAME`), and the open outputs (`PINCONNECTEMPTY`).
- If a module that gets feedthroughs is also used by a module outside the top module's
  hierarchy, such as another chip in the same sources, `abut` warns: the new ports are
  unconnected there. `layout = "unique"` makes a copy, also for a single instance.
- `abut plan` reports the layouts of each module and what each instance leaves unused.

[examples/tile_row](../examples/tile_row/routes.toml) is a row of four tiles that
share one layout and three feedthroughs.

**Tiles that share a layout need a gap between them,** wide enough for short wires
between facing pins. With no gap, pins that touch are connected whatever the netlist
says, and `abut` does not check for this.

## Current limits

Each of these stops with an error that names the limit, not wrong output.

- Routes into a wrapper need it to be the only instance of its module.
- A net can enter a wrapper once and leave it once, and enters by one port: a wrapper that
  connects two ports to a net cannot be routed into for that net. A net that stays inside a
  wrapper cannot be routed through a block outside it.
- Logic in a port connection, such as `.p(a & b)` or `.p(bus[i])`, stays on the original
  net. Interfaces are rejected.
- All bits of a route must come from one port. If a route carries only some bits of a
  connection, `abut` cannot split it if it is an unpacked array or struct, a signed net on a
  wider port, or an enum inside another type.
- If a route leaves the wrapper that drives its net after another block, or goes to an output
  port, no other route can have only some of the same bits.
- What is routed must have a packed type, such as a vector, an enum or a packed struct. Whole
  unpacked structs and arrays, and `real`, are rejected.
- `abut` must be able to repeat a routed net's declaration. It cannot if a struct is
  declared by a macro, or if an `enum` is written in place instead of with a `typedef`.
- A module that needs a feedthrough must have an ANSI port list.
- Instances that get different copies of a module must be declared in separate
  statements, not `tile u_t0 (...), u_t1 (...);`.
- A module that also has instances where `abut` does not look (in generate blocks, or in
  wrappers that no route goes into) can get feedthroughs only in copies, because editing it
  would change those instances too.
- `inout`s and nets with several drivers cannot be routed.
- Routes cannot go to, from or through an instance of a module
  [without source](sources.md#modules-without-source).
- Two source files cannot have the same name.
- A top-level port must have the same name as its net, unlike `input .p(n)`. A net cannot be
  routed to an output port that is the net itself if logic in the top module reads it too.
- A route cannot go through blocks in a wrapper that an `assign` crosses from an input to an
  output.
- Text that comes from a macro or an included file cannot be edited.
- Only sinks on direct child instances of the top module or a wrapper can be rerouted. If a
  net is also read elsewhere there (logic, instances in generate blocks
  or without source, hierarchical references), its route must list the sinks it goes `to`; the
  other reads stay on the original net, and `abut` reports them.
- All registers on a net must be on the same clock. `abut` cannot check that the net's
  driver and sinks use it too.
- A block that reads a net and passes it on must have a port that connects to exactly the
  net, or the part of it, that is routed.
