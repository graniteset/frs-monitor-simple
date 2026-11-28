# Run a post-route hold-repair experiment against an existing routed checkpoint.
# This does not modify the source Vivado project or the input DCP.
#
# Required environment variables:
#   FRS_HOLD_DCP  Path to an existing routed .dcp
#   FRS_HOLD_OUT  Disposable output directory for reports/checkpoint/bitstream

if {![info exists ::env(FRS_HOLD_DCP)] || ![info exists ::env(FRS_HOLD_OUT)]} {
  error "Set FRS_HOLD_DCP and FRS_HOLD_OUT to a routed checkpoint and disposable output directory."
}
set input_dcp [file normalize $::env(FRS_HOLD_DCP)]
set out_dir [file normalize $::env(FRS_HOLD_OUT)]
if {![file isfile $input_dcp]} { error "Routed checkpoint not found: $input_dcp" }
file mkdir $out_dir

open_checkpoint $input_dcp
report_timing_summary -delay_type min_max -report_unconstrained -max_paths 100 \
  -file [file join $out_dir pre_hold_fix_timing.rpt]
report_timing -delay_type min -max_paths 100 -path_type full_clock_expanded \
  -file [file join $out_dir pre_hold_fix_paths.rpt]

# Repair only actual routed data paths; do not hide paths with timing exceptions.
set hold_fix_mode normal
if {[info exists ::env(FRS_HOLD_FIX_MODE)]} {
  set hold_fix_mode $::env(FRS_HOLD_FIX_MODE)
}
if {$hold_fix_mode eq "aggressive"} {
  phys_opt_design -aggressive_hold_fix
} elseif {$hold_fix_mode eq "explore"} {
  phys_opt_design -directive ExploreWithHoldFix
} elseif {$hold_fix_mode eq "normal"} {
  phys_opt_design -hold_fix
} else {
  error "FRS_HOLD_FIX_MODE must be normal, aggressive, or explore."
}

report_timing_summary -delay_type min_max -report_unconstrained -max_paths 100 \
  -file [file join $out_dir post_hold_fix_timing.rpt]
report_timing -delay_type min -max_paths 100 -path_type full_clock_expanded \
  -file [file join $out_dir post_hold_fix_paths.rpt]
report_drc -file [file join $out_dir post_hold_fix_drc.rpt]
report_route_status -file [file join $out_dir post_hold_fix_route_status.rpt]

# Do not emit a deployable bitstream unless both timing directions are clean.
set setup_paths [get_timing_paths -quiet -delay_type max -max_paths 1]
set hold_paths [get_timing_paths -quiet -delay_type min -max_paths 1]
if {[llength $setup_paths] == 0 || [llength $hold_paths] == 0} {
  error "Could not obtain setup and hold timing paths for the strict timing gate."
}
set setup_slack [get_property SLACK [lindex $setup_paths 0]]
set hold_slack [get_property SLACK [lindex $hold_paths 0]]
puts "POST_ROUTE_SETUP_SLACK_NS=$setup_slack"
puts "POST_ROUTE_HOLD_SLACK_NS=$hold_slack"
if {$setup_slack < 0.0 || $hold_slack < 0.0} {
  error "Refusing bitstream: setup slack=$setup_slack ns, hold slack=$hold_slack ns."
}

write_checkpoint -force [file join $out_dir post_hold_fix.dcp]
write_bitstream -force [file join $out_dir post_hold_fix.bit]

puts "POST_ROUTE_HOLD_FIX_DCP=[file join $out_dir post_hold_fix.dcp]"
puts "POST_ROUTE_HOLD_FIX_REPORTS=$out_dir"
