# Power grid for the top and the blocks. Modified from ORFS's
# BLOCKS_grid_strategy.tcl and BLOCK_grid_strategy.tcl for ASAP7, which are
# Copyright (c) 2018-2023, The Regents of the University of California, under the
# BSD 3-Clause License in THIRD_PARTY_LICENSES. The changes are for DRC:
#
#   - Vias between wide straps are bars as wide as the strap, as the design rules
#     ask, not arrays of square cuts. The technology LEF has them for one strap
#     width per layer, so M5 straps are 0.216 wide and M6 straps 0.288.
#   - The top's M5 ring is 0.408 wide. The most allowed is 0.480.
#   - Between M2 and M5, M3 is split into separate wires, one for each cut.
#
# If a via does not fit, OpenROAD only warns (PDN-0110) and leaves it out, and
# DRC does not notice either. Look for that warning after changing anything here.
set m4_m5 M5_M4widePWR0p864
set m5_m6 M6_M5widePWR1p152

set is_top [expr { [llength [find_macros]] > 0 }]

set_voltage_domain -name CORE -power VDD -ground VSS
define_pdn_grid -name grid -voltage_domains CORE -pins [expr { $is_top ? "M6" : "M5" }]

add_pdn_stripe -grid grid -layer M1 -width 0.018 -pitch 0.54 -offset 0 -followpins
add_pdn_stripe -grid grid -layer M2 -width 0.018 -pitch 0.54 -offset 0 -followpins
add_pdn_connect -grid grid -layers { M1 M2 }
add_pdn_connect -grid grid -layers { M2 M5 } -fixed_vias $m4_m5 -split_cuts { M3 0.072 }

if { $is_top } {
  add_pdn_ring -grid grid -layers { M5 M6 } -widths { 0.408 0.288 } \
    -spacings { 0.12 0.096 } -core_offset 0.504
  add_pdn_stripe -grid grid -layer M5 -width 0.216 -spacing 0.072 -pitch 2.16 \
    -offset 1.5 -extend_to_core_ring
  # The offset keeps M6 straps off the ends of the blocks' M5 straps and
  # rings, where a via would not fit.
  add_pdn_stripe -grid grid -layer M6 -width 0.288 -spacing 0.096 -pitch 4.32 \
    -offset 2.016 -extend_to_core_ring
  add_pdn_connect -grid grid -layers { M5 M6 } -fixed_vias $m5_m6

  # Connect the blocks' M5 straps to the top's M6 straps. The halo keeps the top's
  # M5 straps away from the blocks' pins.
  set halo_x $::env(MACRO_ROWS_HALO_X)
  set halo_y $::env(MACRO_ROWS_HALO_Y)
  define_pdn_grid -macro -cells { a b c d } -name blocks -voltage_domains CORE \
    -halo "$halo_x $halo_y $halo_x $halo_y"
  add_pdn_connect -grid blocks -layers { M5 M6 } -fixed_vias $m5_m6
} else {
  add_pdn_ring -grid grid -layers { M5 M4 } -widths { 0.216 0.216 } -spacings 0.072 \
    -core_offset 0.084
  add_pdn_stripe -grid grid -layer M5 -width 0.216 -spacing 0.072 -pitch 2.976 \
    -offset 1.5 -extend_to_core_ring
  add_pdn_connect -grid grid -layers { M4 M5 } -fixed_vias $m4_m5
}
