# 0008: Nets that touch the top module's ports

- **Status:** Accepted
- **Date:** 2026-12-26

## Context

`abut` rejects any route for a net that is a port of the top module. If blocks fill the
top's whole area, a signal between the edge of the chip and an inner block has to cross
the blocks at the edge. Today that feedthrough has to be written by hand, or the block
moved to the edge.

`abut nets` does not list these connections either, so nothing shows that one of them
needs a feedthrough.

An input is the simple case. Its net starts at the port instead of at a block, and the
sinks move to the net after the feedthrough, as they do now. An output is harder. The last
feedthrough has to drive the port, and the port's name cannot change, so the block that
drives the port has to move to a new net.

## Options considered

How a route names an output port as the place it goes `to`:

- **Its own name,** `to = ["stat_o"]`. It reads naturally and needs no new syntax.
- **A keyword,** such as `to = ["port"]`. A block could have that name.
- **Never,** so that a route for an output always goes to the port. Then a net that also
  goes to other blocks could not take a different path to each.

How an output's driver reaches the feedthrough:

- **Move the driver to a new net.** The port stays connected to a block, and the top module
  gets no logic.
- **Keep the driver's net and add `assign stat_o = ...;`.** The driver's net is the port, so
  it has to be renamed anyway, and the `assign` would be logic in the top module.

## Decision

A route can start at an input port or end at an output port of the top module. The top
module's own ports do not change.

```toml
[[route]]
net = "cfg_i"        # an input: from the port, through u_edge, to u_inner
via = ["u_edge"]

[[route]]
net = "stat_o"       # an output: from u_inner, through u_edge, to the port
via = ["u_edge"]
to = ["stat_o"]      # the port; u_mon reads the net too, and is not on this route
```

The top module goes from this:

```systemverilog
edge_blk u_edge (.clk(clk), .q(q));
inner u_inner (.clk(clk), .cfg(cfg_i), .stat(stat_o));
mon u_mon (.stat(stat_o), .any(any));
```

to this:

```systemverilog
logic [7:0] cfg_i__ft_u_edge;
logic [7:0] stat_o__ft_u_inner;

edge_blk u_edge (.clk(clk), .q(q), .ft_cfg_i_in(cfg_i), .ft_cfg_i_out(cfg_i__ft_u_edge),
                 .ft_stat_o_in(stat_o__ft_u_inner), .ft_stat_o_out(stat_o));
inner u_inner (.clk(clk), .cfg(cfg_i__ft_u_edge), .stat(stat_o__ft_u_inner));
mon u_mon (.stat(stat_o__ft_u_inner), .any(any));
```

### Routes

- **`via` is still in order from the driver:** from the port inwards for an input, and out
  to the port for an output.
- **`to` can name the output port,** by the name of the net. Without `to`, a route goes to
  every sink, and the port is one of them. If a block has the same name as the port, `abut`
  stops.
- **The routes of a net still form a tree.** For an input, it starts at the port.

### Outputs

- **New nets are named after the block they leave,** as now. `stat_o__ft_u_inner` leaves the
  driver, and the net that leaves the last block before the port is `stat_o` itself.
- **The driver only moves if the port is on a route.** If routes go only to other blocks,
  the driver stays on `stat_o`.
- **Sinks without a route move with the driver,** like `u_mon` above. They have to stay
  directly connected to it.
- **If logic in the top module reads the output,** `abut` stops. That logic would now read
  the net after the feedthrough, and `abut` cannot move it.
- **For a part of an output,** the driver's connection must be within the part. With
  `.stat(stat_o)`, a route for `stat_o[7:0]` stops. With
  `.stat({stat_o[15:8], stat_o[7:0]})` it works.

### Existing features

- **Registers** delay what comes in or goes out of the top module, which its surroundings
  have to expect. The report gives the number of cycles for the port as for any other sink.
- **`[[aligned]]`** treats the top's output ports as one more reader. If `stat_o` and
  `stat_valid_o` are aligned, they must leave the top after the same number of cycles.
- **`abut nets --ports`** also lists connections to ports, with `(port)` as one end. They
  are not listed by default, because a clock or a reset adds a line for almost every block.
  Without the option, a line below the list says how many were left out.
- **The type of a port** is copied from its declaration, as for other nets. This is new work:
  `abut` now copies only plain vectors from a port list, not structs.

### Not included

- **`inout` ports.**
- **Ports joined to a block by logic,** including `assign stat_o = stat;`. Connect the block
  to the port directly.
- **An input that goes straight to an output,** with no block at either end.

[Decision 0011](0011-plain-assigns.md) later added both for a plain `assign`.

### Order of work

Each step is useful without the next:

1. `abut nets --ports`.
2. Input ports.
3. Output ports.

## Consequences

- Blocks can fill the top's whole area without hand-written feedthroughs at its edge.
- For the first time, `abut` edits the connection of a net's driver, not only of its sinks.
- After routing, an output's name refers to the net after the last feedthrough. Constraints
  and testbenches that use `stat_o` inside the top see the end of the path, not the start.
- In the layout, the top's pin has to be where the edge block's feedthrough pin is. `abut`
  does not place either of them.
- This is one part of routing through nested blocks, where a net enters a block and crosses
  the blocks inside it. It lets a net go from a module's port to a block inside, or back.
  Crossing a module completely is an input that goes straight to an output, so it is left
  to a later decision on nesting, which can add the ports at every level at once.
