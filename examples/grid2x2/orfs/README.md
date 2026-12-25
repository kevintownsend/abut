# grid2x2 in OpenROAD-flow-scripts

The 2x2 example as an abutted floorplan on ASAP7. Each block is hardened by
itself, then the four are placed edge to edge:

```
+-------------------------+
|  ring of cell rows      |
|     +-----+-----+       |
|     | u_a | u_b |       |
|     +-----+-----+       |
|     | u_c | u_d |       |
|     +-----+-----+       |
+-------------------------+
```

`a_to_d` crosses `u_b` through the feedthrough `abut` adds, and the pins on the
shared edges touch.

**Status:** builds to GDS with the `openroad/orfs:latest` Docker image of
2026-12-25, with no routing DRC, setup or hold violations. The 17 wires between
blocks connect only through their touching pins; the router adds nothing to them.
In `u_b` the feedthrough is plain wires, with no buffers.

It is not clean in KLayout's stricter ASAP7 deck (`make drc`, about 7 minutes),
which reports 112 violations. None is on an edge shared by two blocks. 99 are in
the power grid's or router's vias and power straps, 4 in the standard flip-flop
cell, and 9 in routing: 6 in the top, 2 in `b` beside its feedthrough output pins,
and 1 in `c`. See [issue 2](https://github.com/kevintownsend/abut/issues/2).

`tests/test_orfs_example.py` checks the pins and placement without OpenROAD.

| File | |
| ---- | - |
| `config.mk` | The top module |
| `block.mk` | The four blocks |
| `rtl.mk` | The RTL, and how `abut` is run |
| `pins.tcl` | Pin positions in each block |
| `macros.tcl` | Block positions in the top |
| `constraint.sdc` | Timing constraints |

## Running it

You need [OpenROAD-flow-scripts](https://openroad-flow-scripts.readthedocs.io)
(ORFS). Use a version from October 2026 or later, which has
`SYNTH_VERILOG_SURGERY` and `ABSTRACT_LEF_ARGS`.

If ORFS is installed locally, run in its `flow` directory:

```sh
make DESIGN_CONFIG=/path/to/abut/examples/grid2x2/orfs/config.mk \
     ABUT=/path/to/abut/.venv/bin/abut
```

Do not activate `abut`'s virtual environment instead: ORFS would then use its
Python, which does not have the packages ORFS needs.

The ORFS Docker image does not have `abut`'s dependencies. Run `abut` first and
pass its output directory. From the root of this repository:

```sh
mkdir -p build/work
abut route -r examples/grid2x2/routes.toml -o build/routed examples/grid2x2/rtl/*.sv
docker run --rm -u $(id -u):$(id -g) -e HOME=/tmp -v $PWD:/abut \
    -w /OpenROAD-flow-scripts/flow openroad/orfs:latest \
    bash -c 'source ../env.sh && make "$@"' -- \
    DESIGN_CONFIG=/abut/examples/grid2x2/orfs/config.mk \
    ROUTED_RTL=/abut/build/routed WORK_HOME=/abut/build/work
```

The results are in `build/work/results/asap7/grid2x2/base` and pictures of the
layout in `build/work/reports/asap7/grid2x2/base`. It takes two to three minutes. Do not
use `make -j`: ORFS's rules can fail when run in parallel.

To build only the blocks, add the target `build_macros`.

## What to check after a change

- **Block pins:** the block floorplan logs should not say that a pin was moved
  (`PPL-0070`).
- **Abutted nets:** `a_to_d`, `a_to_b` and `a_to_d__ft_u_b` should have no wires in
  the top level's final database. Warnings about pin access (`DRT-0418`,
  `DRT-0419`) mean the pins are off the routing tracks.
- **Timing:** `6_finish.rpt` should report no setup or hold violations. The clock
  reaches each block separately, so paths between blocks are the ones at risk.
