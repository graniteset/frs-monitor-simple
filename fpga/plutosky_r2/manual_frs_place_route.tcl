# Non-project implementation experiment from an FRS synthesis checkpoint.
# This provides a controlled alternate placement route without re-synthesis.
# All checkpoints/reports/bitstreams go to FRS_MANUAL_OUT, not the candidate.
#
# Required: FRS_SYNTH_DCP, FRS_MANUAL_OUT
# Optional: FRS_PLACE_DIRECTIVE (Explore or AggressiveExplore)

if {![info exists ::env(FRS_SYNTH_DCP)] || ![info exists ::env(FRS_MANUAL_OUT)]} {
  error "Set FRS_SYNTH_DCP and FRS_MANUAL_OUT."
}
set synth_dcp [file normalize $::env(FRS_SYNTH_DCP)]
set out_dir [file normalize $::env(FRS_MANUAL_OUT)]
if {![file isfile $synth_dcp]} { error "Synthesis checkpoint not found: $synth_dcp" }
file mkdir $out_dir
set place_directive Explore
if {[info exists ::env(FRS_PLACE_DIRECTIVE)]} { set place_directive $::env(FRS_PLACE_DIRECTIVE) }
if {$place_directive ni {Explore AggressiveExplore}} { error "FRS_PLACE_DIRECTIVE must be Explore or AggressiveExplore." }

open_checkpoint $synth_dcp
report_clocks -file [file join $out_dir clocks.rpt]
opt_design -directive Explore
place_design -directive $place_directive
phys_opt_design -directive ExploreWithAggressiveHoldFix
route_design -directive Explore

# Routed-path repair, retaining all original constraints and exceptions.
phys_opt_design -hold_fix
report_timing_summary -delay_type min_max -report_unconstrained -max_paths 100 \
  -file [file join $out_dir timing.rpt]
report_timing -delay_type min -max_paths 100 -path_type full_clock_expanded \
  -file [file join $out_dir hold_paths.rpt]
report_drc -file [file join $out_dir drc.rpt]
report_route_status -file [file join $out_dir route_status.rpt]
report_utilization -file [file join $out_dir utilization.rpt]

set hold_path [get_timing_paths -delay_type min -max_paths 1]
set setup_path [get_timing_paths -delay_type max -max_paths 1]
if {![llength $hold_path] || ![llength $setup_path]} {
  error "Timing analysis did not return both setup and hold paths."
}
set hold_slack [get_property SLACK [lindex $hold_path 0]]
set setup_slack [get_property SLACK [lindex $setup_path 0]]
puts "MANUAL_ROUTE_WHS=$hold_slack"
puts "MANUAL_ROUTE_WNS=$setup_slack"
if {$hold_slack < 0.0 || $setup_slack < 0.0} {
  write_checkpoint -force [file join $out_dir timing_failed.dcp]
  error "Timing gate failed; refusing to emit a bitstream."
}

write_checkpoint -force [file join $out_dir timing_closed.dcp]
write_bitstream -force [file join $out_dir system_top.bit]
puts "MANUAL_ROUTE_BITSTREAM=[file join $out_dir system_top.bit]"
exit
