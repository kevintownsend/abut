# 0010: Blocks inside other blocks

- **Status:** Accepted, step 3 not built yet
- **Date:** 2026-12-26

## Context

The blocks that touch in a layout are not always at the same level of the RTL. Here the top
module `chip` has a `cluster` that is itself made of blocks:

```
   +-------+-----------------+-------+
   |       | u_cl            |       |
   |  u_a  |   u_l  |  u_r   |  u_d  |
   |       |        |        |       |
   +-------+-----------------+-------+
```

`u_a` drives `data`, which `u_d` reads, and `cfg`, which `u_r` reads. `data` has to cross
`u_l` and `u_r`, and `cfg` has to cross `u_l`.

This record calls `cluster` a **wrapper**: a module that a route goes into, instead of
through as one block. There are two kinds, and their RTL looks the same:

- **Only in the RTL.** The layout places `u_l` and `u_r` next to `u_a` and `u_d`. The wrapper
  has no edges or pins, so its extra ports cost nothing in the layout.
- **With its own layout.** `cluster` is assembled from `u_l` and `u_r`, and then placed as one
  block.

Today `abut` only sees the direct children of the top module. A route through `u_cl` puts
`assign ft_data_out = ft_data_in;` in `cluster`, but if `u_l` and `u_r` fill it, that wire has
no room. Running `abut` once per level does not solve this:

- The second run, on `cluster`, stops, because `ft_data_in` goes straight to an output.
- `abut` rejects `cluster` as the top module if the files also contain `chip`.
- A net that starts or ends inside the cluster, such as `cfg`, does work, if the files are
  split. But its path is divided over two routes files, and neither run can check all of it,
  such as its latency.

## Options considered

How a route says that it goes through a block inside a wrapper:

- **By the path of the instance,** `via = ["u_cl.u_l", "u_cl.u_r"]`. One route describes the
  whole path, as it looks in the layout, and SystemVerilog writes hierarchical names the same
  way. If a wrapper is used several times, the path inside it is repeated for each.
- **With separate routes for each module,** such as `in = "cluster"` on a `[[route]]`. A path
  inside a repeated wrapper is written once. But a net has a different name at each level, so
  the user has to match up the pieces, including ports that `abut` makes up.
- **By flattening the wrapper** before routing. Routing needs nothing new, but this rewrites
  the user's RTL, against [decision 0002](0002-rewrite-by-source-edits.md).

## Decision

Routes name blocks by their path from the top module:

```toml
top = "chip"

[[route]]
net = "data"
via = ["u_cl.u_l", "u_cl.u_r"]

[[route]]
net = "cfg"
via = ["u_cl.u_l"]
to = ["u_cl.u_r"]
```

`abut` adds the ports and nets that each level needs. `cluster` goes from this:

```systemverilog
module cluster (input logic clk, input logic [7:0] cfg_i, output logic [7:0] y);
    logic [7:0] q;
    left  u_l (.clk(clk), .q(q));
    right u_r (.cfg(cfg_i), .q(q), .y(y));
endmodule
```

to this:

```systemverilog
module cluster (input logic clk, input logic [7:0] cfg_i, output logic [7:0] y,
    input  logic [7:0] ft_data_in,
    output logic [7:0] ft_data_out);
    logic [7:0] cfg_i__ft_u_l;
    logic [7:0] ft_data__ft_u_l;
    logic [7:0] q;
    left  u_l (.clk(clk), .q(q), .ft_cfg_in(cfg_i), .ft_cfg_out(cfg_i__ft_u_l),
               .ft_data_in(ft_data_in), .ft_data_out(ft_data__ft_u_l));
    right u_r (.cfg(cfg_i__ft_u_l), .q(q), .y(y),
               .ft_data_in(ft_data__ft_u_l), .ft_data_out(ft_data_out));
endmodule
```

In `chip`, `u_cl` looks like any other block with a feedthrough for `data`. `cfg` needs no
change there.

### Names

- **A net is named where it is highest.** `cfg` is a net of `chip` and has the name `cfg_i`
  inside the cluster, so the route says `cfg`. A net that never leaves the cluster is written
  with its path, `net = "u_cl.q"`.
- **`u_cl.q` cannot be confused with a field of a struct,** because an instance and a net in the
  same module cannot have the same name.
- **Feedthroughs are named after the net without its path,** so `u_cl.q` gives `ft_q_in`.
  Otherwise two instances of `cluster` could not share a layout. If two nets need the same
  name in one block, `abut` stops, and `feedthrough` can rename one.

### Routes into a wrapper

- **`via = ["u_cl"]` still means the block as a whole,** with the wire in `cluster` itself.
- **`to = ["u_cl.u_r"]` names a block in a wrapper.** Without `to`, a route goes to every
  reader. For a wrapper that the route goes into, those are the readers inside it.
- **If the wrapper reads or drives the net, the route uses the port it has.** Only a net that
  the wrapper did not have gets a new input, and only one that did not leave it gets a new
  output. This extends [decision 0009](0009-read-and-pass-on.md) to wrappers. The port must
  connect to one net or part, which contains the bits that are routed, and be the wrapper's
  only one for that net.
- **Inside the wrapper, the rules of [decision 0008](0008-top-level-ports.md) apply.** Readers
  without a route stay where the net enters, and a driver moves to a new net if its output is
  routed.
- **What is outside the driver's wrapper gets the net from its one output.** If a route takes
  the net through another block before that output, `abut` stops unless a route through that
  block also goes to every other reader outside. They would get its delay without asking.
- **A net enters a wrapper at most once, and leaves it at most once.** `abut` stops at a path
  such as `["u_cl.u_l", "u_b", "u_cl.u_r"]`.

### Wrappers with several instances

All instances of `cluster` share its text, so a change for one changes all. As in
[decision 0005](0005-repeated-modules.md), the user chooses with a `[[module]]` entry, and there
is no default:

- **`layout = "unique"`** gives each instance its own copy of the wrapper. If the wrapper is only
  in the RTL, this costs nothing in the layout, because the blocks inside can still share
  theirs.
- **`layout = "shared"`**, or a group, keeps one wrapper. Its instances must then have the same
  paths inside:
  - A net that crosses the wrapper takes the feedthrough with its name. Every net that uses
    that feedthrough must take the same path inside. Where an instance does not use it, its
    input is tied to 0.
  - A net that starts or ends inside must have a matching route in every instance. If one is
    missing, `abut` stops and names it.

The blocks inside are grouped by path too, such as `instances = ["u_c0.u_l", "u_c1.u_l"]`. Two
that come from the same line of a shared wrapper must be in the same group. A copy for one
instance is named after its path: `left__u_c0__u_l`.

### Existing features

- **Registers** go in the blocks inside, as in any other block. The clocks of a net's registers
  must be the same net when followed up to the top. The latency report and `[[aligned]]` cover
  the whole path.
- **`abut nets --open cluster`** lists the blocks inside `cluster` instead of `cluster` itself, with
  nets named as in a route. `abut` cannot tell a wrapper from a block, so it has to be asked.
  With `-r`, the wrappers that routes go into are opened too.

### Not included

- **A net between two blocks in a wrapper that goes around through a block outside it.** This
  would need a new output and a new input for a net the wrapper keeps to itself.
- **A net that enters or leaves a wrapper more than once.**
- **Wrappers in generate blocks or instance arrays,** as for blocks today.
- **Logic in a wrapper that joins its ports to its blocks,** including `assign`. It stays on
  the original net, as in the top module. [Decision 0011](0011-plain-assigns.md) later
  added plain assigns.

### Order of work

Each step is useful without the next:

1. Read all levels into the model, and add `abut nets --open`.
2. Routes into wrappers that have one instance.
3. Wrappers with several instances.

## Consequences

- The levels of the RTL no longer have to match the layout. A floorplan can place blocks from
  any level next to each other.
- The model describes one module today. It has to describe a tree of them, with nets that
  continue through ports. This is the largest change to `abut` so far.
- The planner can split each route into one piece per level. Each piece is then a route in one
  module, which it already handles, except for one that goes straight from an input to an
  output.
- That exception is also what a net from an input of the top module straight to one of its
  outputs needs, but `assign` between the two is still logic, so it stays unsupported.
- Routes for many instances of a wrapper repeat the path inside it. If that gets long, a later
  decision can add a way to write it once.
- If a wrapper has its own layout, its pins for a feedthrough must be where the pins of the
  blocks inside are. `abut` does not place either of them.
