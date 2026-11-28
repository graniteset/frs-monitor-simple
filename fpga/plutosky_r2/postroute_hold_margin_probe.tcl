# Diagnostic post-route hold-margin experiment against a saved routed DCP.
# This is deliberately non-deployable: it writes reports and a checkpoint only,
# never a bitstream, and does not modify the source project or input DCP.
#
# Required environment variables:
#   FRS_HOLD_DCP     routed checkpoint below this repository's work/ directory
#   FRS_HOLD_OUT     new, disposable output directory below work/
# Optional:
#   FRS_HOLD_TARGET_NS   temporary hold-uncertainty target (default 0.500 ns)
#   FRS_HOLD_CLOCKS      comma-separated exact clock names (default is the
#                        primary RX clock and its two AD936x divided clocks)

if {![info exists ::env(FRS_HOLD_DCP)] || ![info exists ::env(FRS_HOLD_OUT)]} {
  error "Set FRS_HOLD_DCP and FRS_HOLD_OUT."
}
set script_dir [file dirname [file normalize [info script]]]
set repo_root [file normalize [file join $script_dir ../..]]
set work_root [file normalize [file join $repo_root work]]
set input_dcp [file normalize $::env(FRS_HOLD_DCP)]
set out_dir [file normalize $::env(FRS_HOLD_OUT)]
if {![string match "${work_root}/*" $input_dcp] || ![file isfile $input_dcp]} {
  error "Refusing checkpoint outside work/ or missing checkpoint: $input_dcp"
}
if {![string match "${work_root}/*" $out_dir] || [file exists $out_dir]} {
  error "Output must be a new directory below work/: $out_dir"
}
set target_ns 0.500
if {[info exists ::env(FRS_HOLD_TARGET_NS)]} {
  set target_ns $::env(FRS_HOLD_TARGET_NS)
}
if {![string is double -strict $target_ns] || $target_ns <= 0.0 || $target_ns > 1.0} {
  error "FRS_HOLD_TARGET_NS must be a positive number <= 1.0 ns."
}
set requested_clock_names {rx_clk clk_div_sel_0_s clk_div_sel_1_s}
if {[info exists ::env(FRS_HOLD_CLOCKS)]} {
  set requested_clock_names [split $::env(FRS_HOLD_CLOCKS) ,]
}
if {![llength $requested_clock_names]} {
  error "FRS_HOLD_CLOCKS must contain at least one exact clock name."
}
set seen_clock_names [dict create]
set repair_clocks {}
foreach clock_name $requested_clock_names {
  # Exact clock identifiers only: reject Tcl/glob syntax, whitespace, empty
  # fields, and duplicates before querying the design.
  if {![regexp {^[A-Za-z][A-Za-z0-9_]*$} $clock_name]} {
    error "Invalid exact clock name in FRS_HOLD_CLOCKS: '$clock_name'"
  }
  if {[dict exists $seen_clock_names $clock_name]} {
    error "Duplicate clock name in FRS_HOLD_CLOCKS: '$clock_name'"
  }
  dict set seen_clock_names $clock_name 1
}
file mkdir $out_dir
open_checkpoint $input_dcp
set original [get_timing_paths -quiet -delay_type min -max_paths 1]
if {![llength $original]} { error "No pre-repair hold path found." }
set original_slack [get_property SLACK [lindex $original 0]]
puts "FRS_PROBE_BASE_HOLD_SLACK_NS=$original_slack"

# The tight paths are in the generated AD936x sample clocks, not just their
# primary source. Apply a temporary repair target to each exact clock object.
# The uncertainty is removed before final reports, so reported slack is against
# the original timing constraints rather than this diagnostic repair target.
foreach clock_name $requested_clock_names {
  set clock_obj [get_clocks -quiet $clock_name]
  if {[llength $clock_obj] != 1 || [get_property NAME $clock_obj] ne $clock_name} {
    error "Expected exactly one clock named '$clock_name'; found $clock_obj"
  }
  lappend repair_clocks $clock_obj
}
puts "FRS_PROBE_REPAIR_CLOCKS=$requested_clock_names"
set_clock_uncertainty -hold $target_ns $repair_clocks
phys_opt_design -aggressive_hold_fix
set_clock_uncertainty -hold 0.000 $repair_clocks

report_timing_summary -check_timing_verbose -report_unconstrained -max_paths 50 \
  -file [file join $out_dir frs_impl_timing.rpt]
report_timing -delay_type min -max_paths 100 -path_type full_clock_expanded \
  -file [file join $out_dir frs_impl_hold_paths.rpt]
report_drc -file [file join $out_dir frs_impl_drc.rpt]
report_methodology -file [file join $out_dir frs_impl_methodology.rpt]
report_route_status -file [file join $out_dir frs_impl_route_status.rpt]
report_utilization -file [file join $out_dir frs_impl_utilization.rpt]
set setup [get_timing_paths -quiet -delay_type max -max_paths 1]
set hold [get_timing_paths -quiet -delay_type min -max_paths 1]
if {![llength $setup] || ![llength $hold]} { error "No final setup/hold timing path found." }
set setup_slack [get_property SLACK [lindex $setup 0]]
set hold_slack [get_property SLACK [lindex $hold 0]]
puts "FRS_PROBE_TARGET_NS=$target_ns"
puts "FRS_PROBE_FINAL_SETUP_SLACK_NS=$setup_slack"
puts "FRS_PROBE_FINAL_HOLD_SLACK_NS=$hold_slack"
write_checkpoint -force [file join $out_dir frs_impl_hold_margin_probe.dcp]
puts "FRS_PROBE_OUTPUT=$out_dir"
close_design
exit
