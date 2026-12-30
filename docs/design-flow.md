# Designing with abutted blocks

How to take a design from RTL to abutted, or nearly abutted, blocks. For the reasons
to do this, see [Why abut blocks?](why-abutment.md)

```
 1. Split the design into blocks
 2. Lay out the blocks             <-----------------+
 3. Find the nets that need feedthroughs             |
 4. Write their paths in a routes file               |  repeat until
 5. Run abut                                         |  it all fits
 6. Assign pins                                      |
 7. Place and route the blocks, assemble and check --+
```

`abut` does step 5 and helps with step 3. The other steps are yours, or your place and route tool's.
Expect to go around the loop several times. It is meant to be cheap: the original RTL
does not change, only the floorplan and the routes file do.

The example is [examples/grid2x2](../examples/grid2x2): four blocks, where A sends a
bus to D and a flag to B.

## 1. Split the design into blocks

Make a top module that only instantiates blocks and connects them:

```systemverilog
a u_a (.clk(clk), .to_d(a_to_d), .to_b(a_to_b));
b u_b (.clk(clk), .from_a(a_to_b), .flag_q(flag_q));
c u_c (.clk(clk), .count(count));
d u_d (.clk(clk), .from_a(a_to_d), .data_q(data_q));
```

Choose blocks that keep most connections inside, and that you expect to be able to
place next to the blocks they talk to most.

What `abut` and abutment need from the top module:

- **The blocks are instantiated directly in it,** or in a wrapper module that is used once.
  They cannot be in a generate loop or an instance array.
- **Named connections to nets, parts of nets or constants,** such as `.from_a(a_to_d)`,
  `.i(bus[7:0])` or `.i({a, b})`. Interfaces are rejected.
- **Packed types on the nets you route:** vectors, enums or packed structs, not unpacked types.
- **No logic that uses nets between blocks,** also not in a connection such as
  `.i(a & b)`. With abutted blocks there is no place for it, so move it into a block.
  `abut` accepts such logic, but leaves it on the original net.
- **A whole port for a signal that a block uses and passes on.** If B reads `bus[7:0]` and C
  needs it from B, one port of B must connect to exactly `bus[7:0]`.

See [Current limits](architecture.md#current-limits) for the full list.

## 2. Lay out the blocks

Estimate each block's size, for example by synthesizing it alone, and arrange the
blocks on paper or in your floorplanning tool:

```
 +-----+-----+
 | u_a | u_b |
 +-----+-----+
 | u_c | u_d |
 +-----+-----+
```

- **Place blocks with many connections next to each other.** Every net between
  neighbors is one that needs no feedthrough.
- **Place blocks that connect to the chip's inputs and outputs on the outside.** An inner
  block can only reach them through feedthroughs in the blocks around it.
- **Make neighbors' shared edges line up,** and use sizes that are whole numbers of
  placement rows and routing tracks, so that pins on both sides can be on a track.
- **Decide on gaps now.** With a gap, facing pins are joined by short wires. Without
  one they must touch.

## 3. Find the nets that need feedthroughs

`abut nets` lists the nets between blocks, with one line for each sink:

```console
$ cd examples/grid2x2
$ abut nets --top top rtl/*.sv
net     bits  from  to
a_to_b     1  u_a   u_b
a_to_d     8  u_a   u_d
2 net(s) between blocks, 2 connection(s)
7 connection(s) to the top module's ports not listed; --ports lists them
```

For a design with many files, use a file list; see [Giving abut your design](sources.md).

Compare each line with the floorplan. If the two blocks share an edge, or face each
other across a gap, the connection needs nothing. Touching at a corner does not count.
Here `u_a` and `u_b` are neighbors, but `u_a` and `u_d` are not, so `a_to_d` needs a
feedthrough.

`abut` cannot make this comparison, because it does not know where the blocks are.

Connections to the top module's own ports are only counted, because clocks and resets
would fill the list. If some blocks are not on the outside, add `--ports` to list them too,
with `(port)` as one end, and check that each block with one is where the port is. The
clock is an exception: leave it to clock tree synthesis.

If a module in the list is only a wrapper around blocks that you place separately, name it
with `--open`, such as `--open cluster`. The list then has the blocks inside it, such as
`u_cl.u_l`. With a routes file, wrappers that a route goes into are opened too.

A plain `assign b = a;`, which some tools that generate top modules write, only gives a net
a second name. `abut` follows it, and lists the connection under the driver's name, `a`.

A net that leaves an opened wrapper by two ports has two names in the top module. Blocks in the
wrapper that read it are listed under one of them, and a note gives the other:

```text
note: b from u_cl.u_s is also called a; blocks reached by both names are listed under b, and a route to them can use either name
```

Use one name for all of them: two names for one path give a block two feedthroughs. A block
outside the wrapper has only the name it is listed under.

It does not follow a net through any other logic in the top module, such as
`assign b = ~a;`. It says so below the list:

```text
note: a from u_a goes to logic or a generate block at top.sv:5; blocks it reaches from there are not listed
```

Look at that line. If the net goes on to another block, connect the two blocks with one net
instead, so that it is listed and can be routed. There are similar notes for blocks in
generate blocks, for blocks [without source](sources.md#modules-without-source) and for `inout`
ports; check those connections by hand.

A note can also say that `abut` cannot split a connection, such as one to a whole unpacked
struct. A route for one field can then only go through blocks inside the wrapper that reads it,
if there is one. To allow others, use a packed struct, or one port for each field.

Once you have a routes file (step 4), give it instead of `--top`, and the list also shows
which blocks each connection passes through:

```console
$ abut nets -r routes.toml rtl/*.sv
net     bits  from  to   via
a_to_b     1  u_a   u_b  -
a_to_d     8  u_a   u_d  u_b
2 net(s) between blocks, 2 connection(s)
7 connection(s) to the top module's ports not listed; --ports lists them
```

If a sink reads only part of a net, the list shows that part, such as `bus[7:0]`. Give the
route the same part, and the feedthrough is no wider than it needs to be.

Every line with `-` should be between neighbors. If one is not, a route is missing. It
would otherwise show up only later, as a net the top level has to route.

If many nets need feedthroughs, try another arrangement before going on. Swapping two
blocks is easier now than after step 7.

## 4. Write the paths in a routes file

For each net on the list, choose which blocks it crosses. Here `a_to_d` can go through
`u_b` or `u_c`. Consider:

- **Length.** Fewer and shorter crossings are faster.
- **Room on the edges.** Every bit takes a pin where it enters and another where it
  leaves. An edge has at most its length divided by the pin spacing, per layer: in this
  example 17.28 µm at 0.192 µm is 90 pins.
- **Room in the block.** Feedthroughs use routing that the block may need itself. Prefer
  blocks that are not crowded.

Write the choice down, with the floorplan it is based on:

```toml
# Floorplan:
#
#   u_a  u_b
#   u_c  u_d
#
# u_a and u_d touch only at a corner. u_c would do as well as u_b.
top = "top"

[[route]]
net = "a_to_d"
via = ["u_b"]
```

This file is the record of why each feedthrough exists. Keep it in version control
with the RTL.

- **`via`** lists the blocks to cross, in order from the driver. It does not include
  the driver or the sinks.
- **Several sinks** can have different paths, with one route for each and `to` naming
  the sinks. Routes may share their first blocks, which then get one feedthrough:

  ```toml
  [[route]]
  net = "n"
  via = ["u_x"]
  to = ["u_p"]

  [[route]]
  net = "n"
  via = ["u_x", "u_y"]
  to = ["u_q"]
  ```

- **Nets of the top module's ports** can have routes too. For an input, `via` starts at the
  port. For an output it ends there, and `to` can list the port by its name:

  ```toml
  [[route]]
  net = "cfg_i"        # an input, through u_edge to the blocks that read it
  via = ["u_edge"]

  [[route]]
  net = "stat_o"       # an output, through u_edge to the port only
  via = ["u_edge"]
  to = ["stat_o"]
  ```

- **Nets joined by an `assign`** use the name at the driver, which is also the one in
  `abut nets`. `to` still lists blocks and output ports:

  ```toml
  [[route]]
  net = "a_data"       # with `assign c_in[7:0] = a_data;`, on to the block that reads c_in
  via = ["u_b"]

  [[route]]
  net = "c_y"          # with `assign y = c_y;`
  via = ["u_d"]
  to = ["y"]
  ```

  All blocks that read the net through the same `assign` need the same route. If they need
  different ones, connect them to the net itself.

- **Blocks on the way can use the net too,** such as an enable for a row of blocks. Each one
  gets an output that continues its own port, and reads the net where the route arrives.
  The last block of the row is a sink, so it does not belong in `via`:

  ```toml
  [[route]]
  net = "en"
  via = ["u_t0", "u_t1"]    # u_t0, u_t1 and u_t2 all read it
  ```

- **Blocks inside a wrapper** are written with their path, in `via` and in `to`:

  ```toml
  [[route]]
  net = "data"
  via = ["u_cl.u_l", "u_cl.u_r"]    # two blocks inside u_cl
  ```

  `abut` adds the ports that the wrapper needs. With `via = ["u_cl"]`, the net crosses the
  wrapper itself, as one block. See
  [Blocks inside other blocks](architecture.md#blocks-inside-other-blocks).

- **Neighbors need no route.** Nets that are not in the file are left as they are.

### Repeated blocks

A feedthrough changes the block's module, and so every instance of it. If the block is
a tile that you want to place and route only once, say so:

```toml
[[module]]
name = "tile"
layout = "shared"
```

All instances then get the feedthroughs that any of them needs. `layout = "unique"`
gives each instance its own copy, and `groups` allows anything in between. Naming
feedthroughs lets different nets use the same one in different tiles. See
[Repeated modules](architecture.md#repeated-modules), and
[examples/tile_row](../examples/tile_row/routes.toml), where three named feedthroughs
do the work of six.

Tiles that share a layout need a gap between them.

### Registered feedthroughs

Some nets are too long to reach their sink in one clock cycle, however well they are
routed. If the design can accept the signal later, put a register in the feedthrough:

```toml
[[module]]
name = "b"
clock = "clk"

[[route]]
net = "a_to_d"
via = ["u_b"]
registers = 1
```

This is not the same as a buffer, which place and route adds by itself and which does not
delay the signal by a cycle. Before using registers:

- **Make sure the design allows the extra cycles.** `abut` reports them, but cannot tell
  whether the design still works.
- **Delay related signals together.** List them under `[[aligned]]`, such as data and its
  valid signal, and `abut` stops if they would arrive in different cycles.
- **Do not register the two directions of a handshake** such as valid and ready. The
  sender would see that the receiver is full too late, and data would be lost. That needs
  a FIFO or credits in the RTL.
- **Blocks along a route see the signal in different cycles.** One that uses it and passes it
  on reads it before its own register, and the next block a cycle later.
- **Do not register clocks, resets or signals that cross clock domains.** `abut` does not
  recognize them.
- **Hold control signals inactive during reset** for longer than the added cycles, with
  the clock running. The registers have no reset of their own.
- **Simulate the output of `abut`,** not only the original RTL, because it now behaves
  differently.

## 5. Run abut

`abut plan` shows the result without writing anything:

```console
$ abut plan -r routes.toml rtl/*.sv
a_to_d: u_a -> u_b -> u_d
  feedthrough in u_b (b): ft_a_to_d_in -> ft_a_to_d_out, 8 bit(s)
1 feedthrough(s)
```

Compare each path with the floorplan: every arrow should be between two neighbors. For
repeated blocks it also lists the feedthroughs that each instance does not use, so you
can compare ways of sharing layouts before spending time on place and route.

Then write the new RTL:

```console
$ abut route -r routes.toml -o out rtl/*.sv
```

Block B now has the ports `ft_a_to_d_in` and `ft_a_to_d_out`, joined by an `assign`, and
the top module sends the bus through them. Your formatting and comments are kept.

- **Use the files in `out/` from here on,** but do not edit them. The next run replaces
  them.
- **Always run `abut` on the original RTL,** not on its own output.
- **Check that nothing changed.** The top module should behave exactly as before, so
  your existing top-level simulation should pass, or use an equivalence checker. If any
  feedthrough has registers, see [below](#registered-feedthroughs) instead.

## 6. Assign pins

Give both ends of every connection between neighbors the same position along their
shared edge, on the same layer. A feedthrough's input goes on the edge where the net
enters and its output on the edge where it leaves:

```
      u_a               u_b
  +---------+       +-----------+
  |    to_d *-------* ft_..._in |
  |         |       |     |     |
  +---------+       | ft_..._out|
                    +-----*-----+
                          |
                    +-----*-----+
                    |   from_a  |
                    |    u_d    |
                    +-----------+
```

- **Keep the bits of a bus in the same order** on both sides.
- **With no gap, the pins must touch exactly,** and be on a routing track in both blocks.
- **With a gap,** keep facing pins close to aligned, because there is little room for
  wires along the gap.
- **Generate the positions of both blocks from one script,** so that they cannot drift
  apart. [pins.tcl](../examples/grid2x2/orfs/pins.tcl) does this for the example.

## 7. Place and route, assemble and check

Place and route each block, then place the results next to each other in the top level.
Things to look at:

- **Timing through feedthroughs.** In block B the feedthrough is a path from input to
  output, so it needs a constraint, and the whole path from A to D has to fit in the clock
  period. If it does not, find a shorter path or
  [register the feedthrough](#registered-feedthroughs).
- **Leftover wires.** With no gap, the top level should have no routing for nets between
  blocks. If it has, a pin is out of place or a net is missing from the routes file.
- **Connections in the final layout.** Check that pins which touch are drawn as metal,
  not only as pin markers. In the 2x2 example they were not at first, and neither the
  router nor the design rule check noticed.
- **Power** in every block, and at the edges where blocks meet.

[examples/grid2x2/orfs](../examples/grid2x2/orfs/README.md) does all of this with
OpenROAD-flow-scripts, with no gap between the blocks. See
[Using abut with OpenROAD-flow-scripts](openroad.md) for running `abut` in that flow.

## When something does not fit

Go back to the earliest step that fixes it:

| Problem | Try |
| --- | --- |
| An edge has too few pins, or a block is too crowded | Another path for some nets (step 4) |
| A path is too slow | A shorter path, or [registers](#registered-feedthroughs) if the design allows the delay (step 4) |
| Many nets cross the same block | Another arrangement (step 2) |
| Tiles have many unused feedthroughs | Shared feedthrough names, or groups (step 4) |
| A net has nowhere to go | Another arrangement (step 2), or another split (step 1) |

After any change to the floorplan, check every route against it again, with
`abut nets -r routes.toml`. `abut` cannot tell that a route has become wrong.
