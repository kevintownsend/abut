# Glossary

Terms used in `abut` and in its documentation. Add a term here the first time
the project depends on it having a precise meaning.

**Abutment-based floorplan**
: A floorplan in which blocks are placed edge to edge, with no top-level
  routing channels between them. Signals between blocks connect directly
  through pins on their shared edges.

**Channel**
: Space between blocks that holds the top-level wires connecting them.

**Feedthrough**
: A signal path that crosses a block without being used by it, so that two
  blocks which do not share an edge can still be connected.

**Group**
: Instances of a module that share one layout, and so one copy of the module's
  RTL. See [decision 0005](decisions/0005-repeated-modules.md).

**Latency**
: The number of clock cycles that the registers on a route add between a net's driver
  and a sink.

**Near-abutment**
: Like abutment, but with a narrow gap between blocks: enough for short wires
  between facing pins, not for wires that run along the gap. See
  [Why abut blocks?](why-abutment.md)

**Registered feedthrough**
: A feedthrough with one or more flip-flops in it, so that the signal arrives one or
  more clock cycles later. Not the same as a *buffered* feedthrough, which has
  repeaters and adds no cycles. See
  [decision 0006](decisions/0006-registered-feedthroughs.md).

**Route**
: The blocks a net passes through, in order, on its way from its driver to one
  or more of its sinks. Each block on a route gets one feedthrough.
