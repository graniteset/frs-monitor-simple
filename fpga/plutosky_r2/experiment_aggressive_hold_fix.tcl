if {![info exists ::env(FRS_FINAL_DCP)]} {
  error "Set FRS_FINAL_DCP to a routed checkpoint."
}
if {![file isfile $::env(FRS_FINAL_DCP)]} {
  error "Routed checkpoint not found: $::env(FRS_FINAL_DCP)"
}
open_checkpoint $::env(FRS_FINAL_DCP)
set out_dir [file dirname $::env(FRS_FINAL_DCP)]
if {[info exists ::env(FRS_OUTPUT_DCP)] && $::env(FRS_OUTPUT_DCP) ne ""} {
  set output_dcp $::env(FRS_OUTPUT_DCP)
} else {
  set output_dcp [file join $out_dir frs_impl_aggressive_hold_fixed.dcp]
}
set rx_hold_clock [get_clocks -quiet rx_clk]
if {[llength $rx_hold_clock] != 1} {
  error "Expected exactly one rx_clk before post-route hold repair."
}
set hold_target 0.300
if {[info exists ::env(FRS_HOLD_TARGET_NS)]} {
  set hold_target $::env(FRS_HOLD_TARGET_NS)
}
if {![string is double -strict $hold_target] || $hold_target < 0.050 || $hold_target > 0.600} {
  error "FRS_HOLD_TARGET_NS must be between 0.050 and 0.600 ns."
}
set_clock_uncertainty -hold $hold_target $rx_hold_clock
phys_opt_design -aggressive_hold_fix
set_clock_uncertainty -hold 0.000 $rx_hold_clock
report_timing_summary -check_timing_verbose -report_unconstrained -max_paths 50 \
  -file [file join $out_dir frs_impl_aggressive_hold_timing.rpt]
report_timing -delay_type min -max_paths 30 -path_type full_clock_expanded \
  -input_pins -file [file join $out_dir frs_impl_aggressive_hold_paths.rpt]
report_drc -file [file join $out_dir frs_impl_aggressive_hold_drc.rpt]
write_checkpoint -force $output_dcp
close_design
