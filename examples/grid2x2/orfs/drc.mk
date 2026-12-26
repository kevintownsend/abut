# Two workarounds for DRC violations in routing. See "DRC" in README.md.
#
# `override` because ASAP7's config.mk, which ORFS reads later, sets both variables.

# The router should keep the end of a wire away from the corners of wires on the next
# track. ASAP7 gives the distance as 24.25 nm on M4 and M5, and 32.25 nm on M6 and M7, but
# OpenROAD rounds these to the normal spacing, and the rule has no effect. Round them up.
# https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/issues/4741
override export TECH_LEF = $(OBJECTS_DIR)/asap7_tech_eol.lef

%/asap7_tech_eol.lef: $(lastword $(MAKEFILE_LIST))
	mkdir -p $(@D)
	sed -e 's/\(EXTENSION 0\.048\) 0\.02425 /\1 0.025 /' \
	    -e 's/\(EXTENSION 0\.048\) 0\.03225 /\1 0.033 /' \
	    $(PLATFORM_DIR)/lef/asap7_tech_1x_201209.lef > $@

# ASAP7's own list, and OR3x1: the router connects to one of its pins off center, which
# leaves a gap in M1 that is too narrow.
override export DONT_USE_CELLS = *x1p*_ASAP7* *xp*_ASAP7* SDF* ICG* OR3x1_ASAP7*
