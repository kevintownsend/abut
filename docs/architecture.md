# Architecture

`abut` is a pipeline of four stages. Each stage reads the output of the one
before it, and only the frontend knows about pyslang.

```
 SystemVerilog ──► frontend ──► Design ─┐
                                        ├─► planner ──► Plan ──► rewriter ──► SystemVerilog
 floorplan.toml ─► floorplan ─► graph ──┘
```

| Stage | Module | Does |
| ----- | ------ | ---- |
| Frontend | `frontend.py` | Parses and elaborates the sources with pyslang and builds the `Design` model (`model.py`): the top module's instances, its nets, and the source location of everything the rewriter may edit. |
| Floorplan | `floorplan.py` | Reads the floorplan and gives the abutment graph: one node per instance, one edge per pair of instances that share an edge. |
| Planner | `planner.py` | For each net whose driver and sink do not abut, finds a path through the graph and turns it into feedthroughs and reconnections. It changes nothing. |
| Rewriter | `rewrite.py` | Applies the plan as text edits to the original files. |

`check.py` uses the frontend and the floorplan to report every net that joins
blocks that do not abut. Run it on the output of `route` to confirm the result
is legal.

## What a feedthrough is in the RTL

For net `a_to_d` from `u_a` to `u_d` through `u_b` (module `b`):

- Module `b` gets `input ft_a_to_d_in`, `output ft_a_to_d_out` and
  `assign ft_a_to_d_out = ft_a_to_d_in;`.
- The top module gets a new net `a_to_d__ft_u_b`.
- `u_b` connects `.ft_a_to_d_in(a_to_d), .ft_a_to_d_out(a_to_d__ft_u_b)`.
- `u_d`'s connection moves from `a_to_d` to `a_to_d__ft_u_b`.

A net with several sinks is routed as a tree, so a block that several paths
pass through gets one feedthrough, not one per sink.

## Current limits

Each of these stops with an error that names the limit, not wrong output.

- Only the top module's direct children are placed; hierarchy below them is
  opaque.
- Port connections must be plain net names (`.p(n)`) or constants; slices and
  concatenations are rejected.
- A module that needs a feedthrough must have one instance (no
  uniquification yet) and an ANSI port list.
- Nets that touch a top-level port, `inout`s, and nets with several drivers
  are skipped and reported. `clk` is skipped this way.
- A block cannot both read a net and pass it on.
- The floorplan is a grid with one instance per cell.
