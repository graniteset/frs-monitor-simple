# Re-run place/route/bitgen after editing constraints on an existing disposable
# FRS candidate; reuses its completed synthesis run.
if {![info exists ::env(FRS_CANDIDATE_XPR)]} {
  error "Set FRS_CANDIDATE_XPR to a disposable frs_clg400_frs.xpr under work/."
}
set candidate_xpr [file normalize $::env(FRS_CANDIDATE_XPR)]
set repo_root [file normalize [file join [file dirname [file normalize [info script]]] ../..]]
set work_root [file normalize [file join $repo_root work]]
if {![string match "${work_root}/*" $candidate_xpr] ||
    [file tail $candidate_xpr] ne "frs_clg400_frs.xpr"} {
  error "Refusing to reimplement anything except a frs_clg400_frs.xpr under work/."
}

open_project $candidate_xpr
source [file join [file dirname [file normalize [info script]]] remove_legacy_rx_clock.tcl]
frs_remove_legacy_rx_clock [file dirname $candidate_xpr]
set bd_files [get_files -all -quiet -filter {NAME =~ "*/system.bd"}]
if {[llength $bd_files] != 1} { error "Expected one block design in the disposable FRS candidate." }
open_bd_design [lindex $bd_files 0]
set ad9361_cell [get_bd_cells -quiet axi_ad9361]
if {[llength $ad9361_cell] != 1} { error "Expected one axi_ad9361 block-design cell." }
foreach {parameter expected} {ADC_INIT_DELAY 23 USE_SSI_CLK 1} {
  set actual [get_property CONFIG.$parameter $ad9361_cell]
  if {$actual ne $expected} {
    error "CLG400 profile mismatch: axi_ad9361 CONFIG.$parameter=$actual, expected $expected."
  }
}
close_bd_design [current_bd_design]
set place_directive Explore
if {[info exists ::env(FRS_PLACE_DIRECTIVE)]} {
  set place_directive $::env(FRS_PLACE_DIRECTIVE)
}
if {$place_directive ni {Default Explore Quick}} {
  error "Unsupported FRS_PLACE_DIRECTIVE '$place_directive'."
}
set route_directive Explore
if {[info exists ::env(FRS_ROUTE_DIRECTIVE)]} {
  set route_directive $::env(FRS_ROUTE_DIRECTIVE)
}
if {$route_directive ni {Default Explore HigherDelayCost}} {
  error "Unsupported FRS_ROUTE_DIRECTIVE '$route_directive'."
}
set timing_xdc [file join [file dirname [file normalize [info script]]] clg400_ad936x_provisional_io_timing.xdc]
if {[info exists ::env(FRS_TIMING_XDC)] && $::env(FRS_TIMING_XDC) ne ""} {
  set timing_xdc [file normalize $::env(FRS_TIMING_XDC)]
}
set script_dir [file dirname [file normalize [info script]]]
source [file join $script_dir configure_clg400_profile_xdcs.tcl]
frs_configure_clg400_profile_xdcs [file dirname $candidate_xpr] $script_dir $timing_xdc
if {[info exists ::env(FRS_HOLD_FIX_LOC)]} {
  # Experimental, path-specific placement probe only. The register is part of
  # the diagnostic PN monitor (not the streaming ADC payload path); keep this
  # out of the production build unless a repeatable routed result justifies it.
  set hold_loc_xdc [file join [file dirname [file normalize [info script]]] pnmon_hold_loc_probe.xdc]
  add_files -fileset constrs_1 -norecurse $hold_loc_xdc
  set_property IS_ENABLED true [get_files -all $hold_loc_xdc]
  set_property PROCESSING_ORDER LATE [get_files -all $hold_loc_xdc]
}
reset_run impl_1
# Physical optimization repairs actual data-path hold timing. It does not
# change timing exceptions or external timing budgets.
set_property STEPS.PHYS_OPT_DESIGN.ARGS.DIRECTIVE ExploreWithHoldFix [get_runs impl_1]
set_property STEPS.PLACE_DESIGN.ARGS.DIRECTIVE $place_directive [get_runs impl_1]
set_property STEPS.ROUTE_DESIGN.ARGS.DIRECTIVE $route_directive [get_runs impl_1]
puts "FRS_PLACE_DIRECTIVE=$place_directive"
puts "FRS_ROUTE_DIRECTIVE=$route_directive"
launch_runs impl_1 -to_step route_design -jobs 4
wait_on_run impl_1
set status [get_property STATUS [get_runs impl_1]]
puts "FRS_IMPL_STATUS=$status"
if {![string match "*route_design Complete*" $status]} { error "FRS place/route failed before strict timing gate." }
open_run impl_1
set reports [file join [file dirname $candidate_xpr] reports]
file mkdir $reports

# Apply the same 300 ps temporary hold-repair target used by the full build.
# The lowest paths are in the vendor ADC-DMA divided clocks, so include those
# exact generated clocks alongside rx_clk. Restore the modeled constraints
# before reports/gating; acceptance requires >=150 ps final worst-hold slack.
set hold_repair_clock_names [list rx_clk clk_div_sel_0_s clk_div_sel_1_s]
set hold_repair_clocks {}
foreach hold_clock_name $hold_repair_clock_names {
  set hold_clock_objects [get_clocks -quiet $hold_clock_name]
  if {[llength $hold_clock_objects] != 1} {
    error "Expected exactly one $hold_clock_name before hold repair; found $hold_clock_objects."
  }
  lappend hold_repair_clocks [lindex $hold_clock_objects 0]
}
set hold_repair_target_ns 0.300
set hold_acceptance_floor_ns 0.150
set pre_repair_hold_paths [get_timing_paths -quiet -delay_type min -max_paths 1]
if {[llength $pre_repair_hold_paths] == 0} { error "Could not obtain pre-repair hold timing path." }
set pre_repair_hold_slack [get_property SLACK [lindex $pre_repair_hold_paths 0]]
puts "FRS_HOLD_SLACK_BEFORE_REPAIR_NS=$pre_repair_hold_slack"
foreach hold_clock $hold_repair_clocks {
  set_clock_uncertainty -hold $hold_repair_target_ns $hold_clock
}
set repair_hold_paths [get_timing_paths -quiet -delay_type min -max_paths 1]
if {[llength $repair_hold_paths] == 0} { error "Could not obtain hold timing path under temporary repair target." }
set repair_hold_slack [get_property SLACK [lindex $repair_hold_paths 0]]
puts "FRS_HOLD_SLACK_WITH_REPAIR_TARGET_NS=$repair_hold_slack"
phys_opt_design -aggressive_hold_fix
foreach hold_clock $hold_repair_clocks {
  set_clock_uncertainty -hold 0.000 $hold_clock
}
report_timing_summary -check_timing_verbose -report_unconstrained -max_paths 50 \
  -file [file join $reports frs_impl_timing.rpt]
report_bus_skew -warn_on_violation -file [file join $reports frs_impl_bus_skew.rpt]
report_drc -file [file join $reports frs_impl_drc.rpt]
report_methodology -file [file join $reports frs_impl_methodology.rpt]
report_utilization -file [file join $reports frs_impl_utilization.rpt]
report_power -file [file join $reports frs_impl_power.rpt]
# Keep CDC diagnosis alongside timing/DRC reports on rerouted candidates too.
# CDC classifications remain diagnostics pending source-level review; this
# route script does not blanket-waive or automatically fail vendor CDC rows.
report_cdc -details -file [file join $reports frs_cdc_details.rpt]
report_clock_interaction -file [file join $reports frs_clock_interaction.rpt]
set setup_paths [get_timing_paths -quiet -delay_type max -max_paths 1]
set hold_paths [get_timing_paths -quiet -delay_type min -max_paths 1]
if {[llength $setup_paths] == 0 || [llength $hold_paths] == 0} {
  error "Could not obtain setup and hold paths for the strict timing gate."
}
set setup_slack [get_property SLACK [lindex $setup_paths 0]]
set hold_slack [get_property SLACK [lindex $hold_paths 0]]
puts "FRS_SETUP_SLACK_NS=$setup_slack"
puts "FRS_HOLD_SLACK_NS=$hold_slack"
puts "FRS_HOLD_ACCEPTANCE_FLOOR_NS=$hold_acceptance_floor_ns"
set impl_dir [get_property DIRECTORY [get_runs impl_1]]
set routed_dcp [file join $reports frs_impl_hold_fixed.dcp]
write_checkpoint -force $routed_dcp
if {$setup_slack < 0.0 || $hold_slack < $hold_acceptance_floor_ns} {
  error "Refusing routed candidate: setup slack=$setup_slack ns, hold slack=$hold_slack ns; require hold >= $hold_acceptance_floor_ns ns. Diagnostic reports and DCP were saved."
}
close_design
puts "FRS_ROUTED_DCP=$routed_dcp"
puts "FRS_BITSTREAM=not generated; run the report acceptance gate and separate gated bitgen step."
close_project
