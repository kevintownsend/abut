# Place the blocks edge to edge:
#
#   u_a u_b
#   u_c u_d
#
# `size` is the blocks' DIE_AREA in block.mk. `origin` is a whole number of rows
# and of M3, M4 and M5 tracks, so that the blocks' pins are on the top's tracks.
# -exact stops place_macro from moving a block to align its pins by itself,
# which could open a gap.
set size 17.28
set origin 10.8

foreach { name column row } {
  u_a 0 1
  u_b 1 1
  u_c 0 0
  u_d 1 0
} {
  place_macro -macro_name $name -exact -location [list \
    [expr { $origin + $column * $size }] \
    [expr { $origin + $row * $size }]]
}
