# Shared by the four blocks. ORFS sets DESIGN_NAME and DESIGN_NICKNAME.
include $(dir $(lastword $(MAKEFILE_LIST)))rtl.mk
include $(GRID2X2)/orfs/drc.mk

export PLATFORM = asap7
export SDC_FILE = $(GRID2X2)/orfs/constraint.sdc

# 17.28 is a whole number of placement rows (0.27) and of M3, M4 and M5 tracks
# (0.036, 0.048), so a block's tracks line up with its neighbor's and the top's.
export DIE_AREA       = 0 0 17.28 17.28
export CORE_AREA      = 2.052 2.16 15.228 15.12
export GDS_LAYER_MAP  = $(GRID2X2)/orfs/layers.map
export IO_CONSTRAINTS = $(GRID2X2)/orfs/pins.tcl
export PLACE_DENSITY  = 0.30

# Leave M6 and up to the top level, which brings in power on M6.
export PDN_TCL           = $(GRID2X2)/orfs/pdn.tcl
export MAX_ROUTING_LAYER = M5

# Obstruct only the shapes in the block, so that pins on a shared edge are not
# next to a neighbor's blanket obstruction.
export ABSTRACT_LEF_ARGS = -bloat_factor 0

# Skip IR drop analysis.
export PWR_NETS_VOLTAGES =
export GND_NETS_VOLTAGES =
