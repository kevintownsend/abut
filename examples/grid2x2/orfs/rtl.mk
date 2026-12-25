# The RTL, for the top module and for each block.
GRID2X2 := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/..)

ifneq ($(ROUTED_RTL),)
  # abut has already run: ROUTED_RTL is its output directory.
  export VERILOG_FILES = $(sort $(wildcard $(ROUTED_RTL)/*.sv))
else
  # Let ORFS run abut on copies of the RTL before synthesis.
  ABUT ?= abut
  export VERILOG_FILES = $(sort $(wildcard $(GRID2X2)/rtl/*.sv))
  export SYNTH_VERILOG_SURGERY = $(ABUT) route
  export SYNTH_VERILOG_SURGERY_ARGS = -r $(GRID2X2)/routes.toml
endif

export SYNTH_HDL_FRONTEND = slang
