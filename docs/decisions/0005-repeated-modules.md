# 0005: The user chooses which instances of a module share a layout

- **Status:** Proposed
- **Date:** 2026-12-25

## Context

`abut` rejects a feedthrough in a module that has more than one instance
([decision 0004](0004-feedthrough-representation.md)). Tiled designs, where
abutment is most useful, are made of such modules.

Adding a feedthrough to one instance means changing the module, and there are two
ways to do that:

- Change it for every instance. All of them keep one layout, but some have
  feedthroughs they do not use.
- Give the instance its own copy (uniquification). Nothing is wasted, but the copy
  has to be placed and routed separately, which can take hours or days.

Which is better depends on the size of the tile and the number of feedthroughs, so
`abut` cannot choose.

### Gaps between tiles

With a gap between two tiles, their facing pins are connected only if the router
draws a wire. Each gap can be wired differently, so identical tiles can use their
feedthroughs for different nets, or not at all. The gap can be narrow: enough for
short wires between facing pins and, if they go there, tie cells. Long nets still
need feedthroughs, because a narrow gap has no room for them.

With no gap, pins that touch are connected, whatever the netlist says. Take a
row of identical tiles, where feedthrough `f` crosses each from left to right:

```
   +--------+--------+--------+--------+
   |   t0   |   t1   |   t2   |   t3   |
   | f----f | f----f | f----f | f----f |
   +--------+--------+--------+--------+
```

- If `f` has the same height on both sides, the whole row is one wire. Net X cannot
  use `f` in `t1` while net Y uses it in `t2`, and an "unused" `f` in `t3` still
  carries whatever is on it in `t2`.
- If the heights differ, each tile's `f` output touches some other pin of the next
  tile, and does so in every pair of neighbors. For example, output `o` can touch the
  next tile's `f` input, and its `f` output the input `i` of the tile after. Then
  every tile drives the tile two to its right, not only the one that needed to.

So within a group of identical abutted tiles, connections repeat from tile to tile.
A net that only some tiles need requires a second layout, a gap, or logic in the
tile.

## Options considered

- **Always uniquify.** Simple, and every feedthrough is used. Gives up the reason to
  tile: one layout, many instances.
- **Always share.** One layout, but feedthroughs that one tile needs take space in
  all of them.
- **Choose per module.** Covers both, but not the common case between them, such as
  one layout for the edge tiles and one for the interior.
- **Choose groups of instances.** Covers all of these. The user has more to write.

## Decision

Repeated modules are supported for tiles with at least a narrow gap between them.
Tiles with no gap are a later extension.

The user divides a repeated module's instances into groups. The instances of a group
share one module, so one layout.

```toml
[[module]]
name = "tile"
groups = [
    { name = "tile_edge", instances = ["u_t0", "u_t3"] },
    { name = "tile_mid",  instances = ["u_t1", "u_t2"] },
]
```

`layout` is a shorthand for the two extremes:

```toml
[[module]]
name = "tile"
layout = "shared"    # one group; or "unique", one group per instance
```

- **No default.** If a route needs a feedthrough in a repeated module that has no
  `[[module]]` entry, `abut` stops and asks for one.
- **Every instance is in exactly one group.** `abut` reports any that is missing.
- **A group has one set of parameter values,** because different values already mean
  different layouts.
- **Copies** are named after their group and written after the original module, in the
  same file. A group with the original's name edits the original instead, and so does
  `layout = "shared"`. `layout = "unique"` names copies `<module>__<instance>`.
- **Instances outside the top module** keep the original. If the original would get
  feedthroughs, `abut` stops, because those instances would change too.
- **`abut plan` reports the cost:** the number of layouts of each module, and the
  feedthroughs that each instance does not use.

### Feedthroughs in a group

A group's module gets every feedthrough that any of its instances needs. To let
different nets use the same one in different instances, a route can name it:

```toml
[[route]]
net = "x"
via = ["u_t1"]
feedthrough = "east0"

[[route]]
net = "y"
via = ["u_t5"]
feedthrough = "east0"
```

The name applies to every block in `via`. A net that turns uses physically different
feedthroughs along its path, so a block can also be given its own name:

```toml
[[route]]
net = "z"
via = [
    { instance = "u_t1", feedthrough = "east0" },
    { instance = "u_t2", feedthrough = "north0" },
]
```

- The ports are `ft_<feedthrough>_in` and `ft_<feedthrough>_out`. The name defaults to
  the net's, so designs without repeated modules do not change.
- Reuse means different nets in different instances. An instance can use a feedthrough
  for only one net; several nets sharing one would need multiplexing, which is not
  covered.
- The nets must have the same width.
- `abut` does not choose what to reuse. That is only safe if the nets enter and leave
  the tile on the same sides, which `abut` does not know.

### Unused feedthroughs

`abut` ties the inputs of unused feedthroughs to 0 and leaves the outputs open.

This is wrong for tiles with no gap if an unused feedthrough's pins touch a
neighbor's, because the netlist then disagrees with the layout. `abut` cannot detect
this, since it knows nothing about placement ([decision 0003](0003-routes-file.md)),
so the documentation has to say it.

### Example

A new example, `examples/tile_row`, with a row of identical tiles shows this, checked with Verilator like
the others. `examples/grid2x2` stays as it is, and stays the only example with an
OpenROAD-flow-scripts setup.

## Consequences

- The user can trade place and route time against wasted feedthroughs, and compare
  choices with `abut plan` before running either.
- The planner works on groups, not modules. A module with one instance is a group of
  one.
- This changes decision 0004: ports are named after the feedthrough, not always the
  net, and a module can be copied as well as edited in place.
- Tying off inputs needs tie cells at the top level, in the gaps or around the tiles.
- Without an OpenROAD run of the new example, how narrow the gaps can be is not known.
- Instances must be written out one by one. In a generate loop or an instance array,
  one iteration cannot be given its own module or connections by a small text edit, so
  these stay unsupported.

## Later: tiles with no gap

`abut` would need to know which pins touch, to connect unused feedthroughs to match
the layout and to reject routes that identical tiles cannot have. The likely form is
an optional list of touching ports, written by the user or generated from a placement
and pin positions. That keeps geometry out of `abut`, as in decision 0003.
