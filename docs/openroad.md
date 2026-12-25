# Using abut with OpenROAD-flow-scripts

OpenROAD-flow-scripts (ORFS) can run a script on copies of the RTL before
synthesis reads them. `abut route` can be that script. In the design's
`config.mk`:

```make
export SYNTH_VERILOG_SURGERY      = abut route
export SYNTH_VERILOG_SURGERY_ARGS = -r $(DESIGN_DIR)/routes.toml \
    $(addprefix -I,$(VERILOG_INCLUDE_DIRS)) $(VERILOG_DEFINES)
```

Replace `$(DESIGN_DIR)` with the directory that holds the routes file. If `abut`
is in a virtual environment, give its full path instead of activating the
environment: ORFS would otherwise use that environment's Python, which does not
have the packages ORFS needs.

ORFS then runs

```
abut route -r routes.toml -I<dir> -D <define> --out-dir <objects>/surgery -- <VERILOG_FILES>
```

and synthesizes the files `abut` writes. If `abut` reports an error, synthesis
stops.

- `VERILOG_FILES` must hold the whole design, including in the configuration of
  each hardened block: `abut` elaborates from the top module in the routes file,
  not from the block being synthesized.
- The copies are in another directory, so list the directories of files
  included by relative path in `VERILOG_INCLUDE_DIRS`.

The tests check this command line. It has also been run in ORFS on the example below.

[examples/grid2x2/orfs](../examples/grid2x2/orfs/README.md) is a complete design
with abutted blocks, pin positions and placement.
