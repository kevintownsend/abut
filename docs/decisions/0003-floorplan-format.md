# 0003: Floorplan as a TOML grid, routing on an abutment graph

- **Status:** Proposed
- **Date:** 2026-12-25

## Context

The planner needs to know which instances abut. Real floorplans have blocks
of different sizes and shapes; the MVP needs only a grid.

## Options considered

- **TOML** (read with the standard library's `tomllib`) or YAML (needs a
  dependency, and has well-known pitfalls). JSON is hard to write by hand.
- **Reading DEF or LEF** directly. That will be needed eventually, but it
  means the floorplan must exist in a physical tool before planning RTL.

## Decision

A TOML file giving each instance a `{ row, col }` cell, plus optional
`[[route]]` hints (`net`, `via`). The floorplan is turned into a networkx
graph with an edge between each pair of instances that share an edge, and the
planner sees only the graph.

## Consequences

- Rectangles of any size, or DEF input, only need a new way to build the
  graph; the planner does not change.
- Edge capacity (how many feedthroughs fit across a shared edge) and pin
  sides will need attributes on the graph's edges.
- `via` is a manual hint. Choosing paths automatically under capacity limits
  is a later decision.
