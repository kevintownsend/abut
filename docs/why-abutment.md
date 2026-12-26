# Why abut blocks?

Large chips are usually split into blocks that are placed and routed separately and
then assembled. This page is about how to arrange those blocks: with space for wiring
between them, or edge to edge. For how to build the second kind, see
[Designing with abutted blocks](design-flow.md).

## Three ways to arrange blocks

```
      Channels             Near-abutment         Abutment

 +-----+     +-----+      +-----+ +-----+      +-----+-----+
 |  A  |     |  B  |      |  A  | |  B  |      |  A  |  B  |
 +-----+     +-----+      +-----+ +-----+      +-----+-----+
     wires go here        +-----+ +-----+      |  C  |  D  |
 +-----+     +-----+      |  C  | |  D  |      +-----+-----+
 |  C  |     |  D  |      +-----+ +-----+
 +-----+     +-----+
```

- **Channels.** The space between blocks holds the wires that connect them, and the
  buffers for those wires.
- **Abutment.** Blocks touch. Two neighbors connect through pins at the same place on
  their shared edge, with no wire in between.
- **Near-abutment.** Blocks are separated by a narrow gap: enough for short wires
  between facing pins, but not for wires that run along it.

| | Channels | Near-abutment | Abutment |
| --- | --- | --- | --- |
| Area between blocks | Grows with the number of wires | Small | None |
| Top-level routing | All nets between blocks | Short wires across the gaps | None between blocks |
| Neighbors' pins | Can be anywhere | Should face each other | Must touch exactly |
| Nets between blocks that are not neighbors | Go through the channels | Need feedthroughs | Need feedthroughs |

Where the process has metal layers to spare, a fourth choice is to keep the upper
layers out of the blocks and route over them. It combines with any of these, and is
how power, and often the clock, reach abutted blocks.

## What you gain

- **Area.** Channels hold no logic. The more signals cross the chip, the wider they
  have to be.
- **Less work at the top level.** Channel widths have to be guessed before routing. If
  one turns out too narrow, the blocks move and the top level is routed again. With
  abutment there is little or nothing to route between blocks.
- **Short connections between neighbors.** A signal leaves one block and is
  immediately in the next.
- **Tiling.** If a design repeats a block, such as a processing element or a memory
  slice, the block can be placed and routed once and used many times. A larger array
  is then more copies, not more routing.

## What it costs

- **Feedthroughs.** A net between two blocks that do not touch has to pass through the
  blocks between them. They get extra ports and wires that have nothing to do with
  their function, and those take routing space and edge length.
- **Blocks depend on each other.** Moving a pin, or resizing a block, affects its
  neighbors. The floorplan has to be settled earlier.
- **Long paths cross several blocks.** Each block sees only its own part of the delay,
  so the total has to be divided between them.
- **Clock and power need another way in,** without channels to carry them. Both can
  come from metal layers above the blocks, but clock buffers still need space inside
  the blocks or around the outside.

It is often not worth it for a design that is small enough to place and route in one
piece, for a few blocks with few signals between them, or while the blocks still
change a lot.

## Abutment or a small gap?

Full abutment saves the last bit of area, but pins that touch are connected whatever
the netlist says. A narrow gap costs little and is more forgiving:

- Facing pins can be slightly out of line, because the router connects them.
- Unused inputs can be tied off in the gap.
- Copies of a tile can be connected differently from each other. With no gap, every
  copy makes the same connections to its neighbors
  ([decision 0005](decisions/0005-repeated-modules.md#gaps-between-tiles) explains
  why).

If in doubt, start with a gap. For tiles that share one layout, `abut` currently
requires one.

## Where abut comes in

Feedthroughs are a consequence of the floorplan, but they have to be in the RTL: the
blocks need the ports before they can be placed and routed. Adding them by hand means
editing the ports of every block on the way and rewiring the top level, and doing it
again each time the floorplan changes.

With `abut`, the RTL stays as it was designed. A small routes file records which
blocks each net crosses, and `abut` generates the RTL with feedthroughs from the two.
When the floorplan changes, you edit the routes file and run `abut` again.

`abut` does not place blocks, choose paths or assign pins. The
[design flow](design-flow.md) shows where those steps fit.
