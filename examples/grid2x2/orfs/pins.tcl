# Pin positions for the four blocks. The pins of a net that crosses a shared edge
# are at the same position along it in both blocks, so they touch when the blocks
# abut:
#
#   a_to_d         u_a right  -> u_b left     positions 0 to 7
#   a_to_b         u_a right  -> u_b left     position 9
#   a_to_d__ft_u_b u_b bottom -> u_d top      positions 0 to 7
#
# Every other pin is on an outside edge.

# Pins at `side`, at consecutive positions from `first`. Positions are 4 tracks
# apart. On the left and right (M4) they start at y = 4.812. On the top and bottom
# (M5) they start at x = 7.5, which keeps them between two of the block's M5
# power straps.
proc pins { side first names } {
  lassign $::env(DIE_AREA) _ _ width height
  set depth 0.48
  set i $first
  foreach name $names {
    set y [expr { 4.812 + 0.192 * $i }]
    set x [expr { 7.5 + 0.192 * $i }]
    switch $side {
      left { set at [list M4 [expr { $depth / 2 }] $y] }
      right { set at [list M4 [expr { $width - $depth / 2 }] $y] }
      bottom { set at [list M5 $x [expr { $depth / 2 }]] }
      top { set at [list M5 $x [expr { $height - $depth / 2 }]] }
    }
    lassign $at layer cx cy
    set shape [expr { $layer eq "M4" ? [list $depth 0.024] : [list 0.024 $depth] }]
    place_pin -pin_name $name -layer $layer -location [list $cx $cy] -pin_size $shape
    incr i
  }
}

proc bus { name width } {
  set bits {}
  for { set i 0 } { $i < $width } { incr i } {
    lappend bits "${name}\[$i\]"
  }
  return $bits
}

switch $::env(DESIGN_NAME) {
  a {
    pins left 0 clk
    pins right 0 [bus to_d 8]
    pins right 9 to_b
  }
  b {
    pins left 0 [bus ft_a_to_d_in 8]
    pins left 9 from_a
    pins bottom 0 [bus ft_a_to_d_out 8]
    pins right 0 clk
    pins right 2 flag_q
  }
  c {
    pins left 0 clk
    pins left 2 [bus count 4]
  }
  d {
    pins top 0 [bus from_a 8]
    pins right 0 clk
    pins right 2 [bus data_q 8]
  }
  default { error "no pin positions for block $::env(DESIGN_NAME)" }
}
