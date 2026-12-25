# For the top module and every block. Times are in ps.
# This does not use the platform's constraints.sdc because that expects data
# inputs, which a, c and top do not have.
create_clock -name clk -period 500 [get_ports clk]

# Targets for paths that continue in another block.
set data_inputs [all_inputs -no_clocks]
set registers [all_registers]
if { [llength $registers] > 0 } {
  set_max_delay -ignore_clock_latency 200 -from $registers -to [all_outputs]
  if { [llength $data_inputs] > 0 } {
    set_max_delay -ignore_clock_latency 200 -from $data_inputs -to $registers
  }
}
if { [llength $data_inputs] > 0 } {
  # In b, the feedthrough.
  set_max_delay 100 -from $data_inputs -to [all_outputs]
}
