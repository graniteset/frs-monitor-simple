if {![info exists ::env(FRS_FINAL_DCP)]} {
  error "Set FRS_FINAL_DCP to a routed checkpoint."
}
if {![file isfile $::env(FRS_FINAL_DCP)]} {
  error "Routed checkpoint not found: $::env(FRS_FINAL_DCP)"
}
open_checkpoint $::env(FRS_FINAL_DCP)
set out_dir [file dirname $::env(FRS_FINAL_DCP)]
report_timing -delay_type min -max_paths 30 -path_type full_clock_expanded \
  -input_pins -nets -file [file join $out_dir frs_hold_paths.rpt]
report_timing_summary -delay_type min -check_timing_verbose \
  -file [file join $out_dir frs_hold_summary.rpt]
close_design
