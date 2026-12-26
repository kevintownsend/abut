# The top module: four abutted blocks inside a ring of standard cell rows, which
# holds the top level's clock and output buffers. See README.md.
include $(dir $(lastword $(MAKEFILE_LIST)))rtl.mk
include $(GRID2X2)/orfs/drc.mk

export PLATFORM        = asap7
export DESIGN_NAME     = top
export DESIGN_NICKNAME = grid2x2
export SDC_FILE        = $(GRID2X2)/orfs/constraint.sdc

export BLOCKS             = a b c d
export SYNTH_HIERARCHICAL = 1

# The blocks cover 10.8 to 45.36 in both directions; see macros.tcl.
export DIE_AREA            = 0 0 56.16 56.16
export CORE_AREA           = 2.052 2.16 54.108 54.0
export MACRO_PLACEMENT_TCL = $(GRID2X2)/orfs/macros.tcl
export MACRO_ROWS_HALO_X   = 0.5
export MACRO_ROWS_HALO_Y   = 0.5
export PLACE_DENSITY       = 0.30
export PDN_TCL             = $(GRID2X2)/orfs/pdn.tcl
export GDS_LAYER_MAP       = $(GRID2X2)/orfs/layers.map

# Skip IR drop analysis.
export PWR_NETS_VOLTAGES =
export GND_NETS_VOLTAGES =
