# 0004: How a feedthrough appears in the RTL

- **Status:** Accepted, changed in part by [0005](0005-repeated-modules.md),
  [0006](0006-registered-feedthroughs.md) and [0009](0009-read-and-pass-on.md)
- **Date:** 2026-12-25

## Context

A feedthrough has to be visible in the RTL so that simulation, lint and
synthesis all see the same connectivity that physical design builds.

## Decision

- An input port `ft_<net>_in` and an output port `ft_<net>_out` on the module,
  joined by a continuous `assign`, with no registers.
- A new top-level net `<net>__ft_<instance>` for each feedthrough's output.
- The module is edited in place. If it has more than one instance, `abut`
  stops; giving one instance its own copy of the module (uniquification) is a
  later decision.

## Consequences

- The names make feedthroughs easy to find in later tools and reports, and let
  `abut` report an attempt to route a net through the same block twice.
- Long nets, or nets that cross many blocks, will need pipeline registers.
  The design should allow a registered feedthrough (with a clock and a
  latency) as a variant of this one.
- Name collisions with existing ports or nets are detected and reported.
