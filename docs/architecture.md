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
| Frontend | `frontend.py` | Parses and elaborates the sources with pyslang and builds the `Design` model (`model.py`): the top module's instances, its nets, and the source location of everything the rewriter may edit. |
| Routes | `routes.py` | Reads the routes file: which blocks each net passes through. |
| Planner | `planner.py` | Checks the routes against the design and turns them into feedthroughs and reconnections. It changes nothing. |
| Rewriter | `rewrite.py` | Applies the plan as text edits to the original files. |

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

## Current limits

Each of these stops with an error that names the limit, not wrong output.

- Only the top module's direct children can be routed through; hierarchy below them is
  opaque.
- Port connections must be plain net names (`.p(n)`) or constants; slices and
  concatenations are rejected.
- A module that needs a feedthrough must have one instance (no
  uniquification yet) and an ANSI port list.
- Nets that touch a top-level port, `inout`s, and nets with several drivers
  cannot be routed.
- Text that comes from a macro or an included file cannot be edited.
- Only sinks on the top module's direct child instances can be rerouted. If a net is also
  read elsewhere (logic in the top module, instances in generate blocks,
  hierarchical references), its route must list the sinks it goes `to`; the
  other reads stay on the original net, and `abut` reports them.
- A block cannot both read a net and pass it on.
