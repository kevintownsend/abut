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

KLayout's stricter ASAP7 deck reports 4 violations, all inside the library's flip-flop.
See [DRC](#drc).

`tests/test_orfs_example.py` checks the pins and placement without OpenROAD.

| File | |
| ---- | - |
| `config.mk` | The top module |
| `block.mk` | The four blocks |
| `rtl.mk` | The RTL, and how `abut` is run |
| `pins.tcl` | Pin positions in each block |
| `macros.tcl` | Block positions in the top |
| `pdn.tcl` | Power grid of the top and the blocks |
| `drc.mk` | Workarounds for DRC violations |
| `layers.map` | GDS layers, with pins drawn as metal |
| `constraint.sdc` | Timing constraints |
| `THIRD_PARTY_LICENSES` | What comes from ORFS and ASAP7, and their licenses |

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

## DRC

To run KLayout's ASAP7 deck, add the target `drc`. It takes about 7 minutes. The report
is `build/work/reports/asap7/grid2x2/base/6_drc.lyrdb`.

It reports 4 violations, all in the flip-flop `DFFHQNx1`:

| Rule | Limit | Reported for |
| ---- | ----- | ------------ |
| `V1.S.4`: V1 corner to corner | 27 nm | Both orientations of the cell |
| `LIG.S.4-5`: LIG spacing | 31 nm | Both orientations of the cell |

These are part of ASAP7's cell library and miss their limits by a fraction of a
nanometer. The other sizes of the cell have them too, and ORFS's own `gcd` design reports
the same. They are not filtered out of the report. Any
other violation is new.

`drc.mk` avoids two more kinds:

- **M4 wires that run side by side for less than 44 nm** (`M4.S.5`). ASAP7's technology LEF
  has a rule against this, but OpenROAD rounds its distance down to where it has no
  effect. `drc.mk` makes a copy of the LEF with the distance rounded up. It can go once
  [ORFS issue 4741](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/issues/4741)
  is fixed.
- **A narrow gap at a pin of `OR3x1`** (`M1.S.2`). The design does not use that cell.

## What to check after a change

- **Block pins:** the block floorplan logs should not say that a pin was moved
  (`PPL-0070`).
- **Abutted nets:** `a_to_d`, `a_to_b` and `a_to_d__ft_u_b` should have no wires in
  the top level's final database. Warnings about pin access (`DRT-0418`,
  `DRT-0419`) mean the pins are off the routing tracks.
- **Pin metal:** ASAP7's own layer map writes pins to the GDS only as markers, so
  abutted blocks have a gap between them that neither OpenROAD nor DRC reports.
  `layers.map` draws them as metal too. Any other abutted design needs the same.
- **Power:** `PDN-0110` in the logs is a power via that did not fit. OpenROAD goes on
  without it, and DRC does not report it. Two are expected, both at (27.6, 34.8) in
  the top, on a strap that other vias connect.
- **Timing:** `6_finish.rpt` should report no setup or hold violations. The clock
  reaches each block separately, so paths between blocks are the ones at risk.
