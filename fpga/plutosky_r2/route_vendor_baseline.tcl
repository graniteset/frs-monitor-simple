# Route an untouched OpenSourceSDRLab CLG400 design as a control for the FRS
# implementation. This script only changes a disposable project copy beneath
# work/; vendor sources and the SD card remain untouched.
#
# Required environment:
#   FRS_VENDOR_XPR    work/vendor/.../zc702.xpr
#   FRS_ADI_IP_REPO   work/.../library
#
# By default the control uses the same ADI BUFIO overlay, CLG400 settings,
# board pin XDC, provisional timing XDC, and hold-fix directive as the FRS
# build. Set FRS_BASELINE_USE_BUFIO=0 to test the unmodified ADI clock path.

set script_dir [file dirname [file normalize [info script]]]
set repo_root [file normalize [file join $script_dir ../..]]
set work_root [file normalize [file join $repo_root work]]
foreach name {FRS_VENDOR_XPR FRS_ADI_IP_REPO} {
  if {![info exists ::env($name)]} { error "Set $name before running this baseline." }
}
set source_xpr [file normalize $::env(FRS_VENDOR_XPR)]
set adi_source [file normalize $::env(FRS_ADI_IP_REPO)]
if {![string match "${work_root}/*" $source_xpr] || [file tail $source_xpr] ne "zc702.xpr"} {
  error "Expected the archived CLG400 zc702.xpr under work/: $source_xpr"
}
if {![string match "${work_root}/*" $adi_source]} {
  error "Expected the staged ADI source catalog under work/: $adi_source"
}
if {![file exists $source_xpr] || ![file isdirectory $adi_source]} {
  error "Vendor XPR or ADI source catalog is missing."
}

# Open the archive project read-only, then make a unique candidate. All
# generated IP products, run data, constraints, and reports live in this copy.
open_project -read_only $source_xpr
set expected_part xc7z020clg400-2
set actual_part [get_property PART [current_project]]
if {![string equal -nocase $actual_part $expected_part]} {
  error "Expected $expected_part, project reports $actual_part"
}
set candidate_dir [file join $work_root "frs_vendor_route_baseline_[clock seconds]_[pid]"]
if {[file exists $candidate_dir]} { error "Refusing to overwrite $candidate_dir" }
save_project_as -exclude_run_results frs_vendor_route_baseline $candidate_dir
close_project

set candidate_xpr [file join $candidate_dir frs_vendor_route_baseline.xpr]
source [file join $script_dir apply_clg400_bufio_capture.tcl]
set use_bufio 1
if {[info exists ::env(FRS_BASELINE_USE_BUFIO)]} {
  set use_bufio $::env(FRS_BASELINE_USE_BUFIO)
}
if {$use_bufio ni {0 1}} { error "FRS_BASELINE_USE_BUFIO must be 0 or 1" }
if {$use_bufio} {
  set adi_overlay [frs_make_clg400_bufio_catalog $adi_source $work_root]
} else {
  set adi_overlay $adi_source
}
puts "BASELINE_CANDIDATE_XPR=$candidate_xpr"
puts "BASELINE_ADI_OVERLAY=$adi_overlay"
puts "BASELINE_USE_BUFIO=$use_bufio"
open_project $candidate_xpr
source [file join $script_dir remove_legacy_rx_clock.tcl]
frs_remove_legacy_rx_clock $candidate_dir
if {![string equal -nocase [get_property PART [current_project]] $expected_part]} {
  error "Candidate project part changed unexpectedly."
}
set_property ip_repo_paths [list $adi_overlay] [current_project]
update_ip_catalog -rebuild
# The archived project was authored in Vivado 2021.1. Upgrade only its
# disposable copy before opening/editing the block design in Vivado 2026.1.
upgrade_ip [get_ips] -log [file join $candidate_dir ip_upgrade.log]
report_ip_status -file [file join $candidate_dir ip_status_after_upgrade.rpt]

set board_sources [get_files -all -quiet -filter {NAME =~ "*system_top.v" || NAME =~ "*ad_iobuf.v"}]
if {[llength $board_sources] != 2} { error "Expected system_top.v and ad_iobuf.v, found $board_sources" }
set_property IS_ENABLED true $board_sources

set bd_files [get_files -all -quiet -filter {FILE_TYPE == "Block Designs"}]
set bd_file ""
foreach candidate $bd_files {
  set candidate_name [get_property NAME $candidate]
  if {[file tail $candidate_name] eq "system.bd" &&
      [string match "*/sources_1/bd/system/system.bd" $candidate_name]} {
    set bd_file $candidate_name
    break
  }
}
if {$bd_file eq ""} { error "Could not locate the primary system.bd" }
open_bd_design $bd_file
set ad9361_cell [get_bd_cells -quiet axi_ad9361]
if {[llength $ad9361_cell] != 1} { error "Expected one axi_ad9361 BD cell" }
foreach {parameter expected} {ADC_INIT_DELAY 23 USE_SSI_CLK 1} {
  set actual [get_property CONFIG.$parameter $ad9361_cell]
  if {$actual ne $expected} { error "Expected $parameter=$expected, got $actual" }
}
validate_bd_design
reset_target all [get_files $bd_file]
generate_target all [get_files $bd_file]
set wrapper [make_wrapper -files [get_files $bd_file] -top]
if {[llength [get_files -all -quiet $wrapper]] == 0} { add_files -norecurse $wrapper }
set_property top system_top [get_filesets sources_1]
set_property top system_top [get_filesets sim_1]
update_compile_order -fileset sources_1

# Match the FRS candidate's board constraint selection and timing model.
set zc702_xdcs [get_files -all -quiet -filter {NAME =~ "*projects/common/zc702/zc702_system_constr.xdc"}]
if {[llength $zc702_xdcs] != 1} { error "Expected one generic ZC702 XDC, found $zc702_xdcs" }
set_property IS_ENABLED false $zc702_xdcs
set timing_xdc [file join $script_dir clg400_ad936x_provisional_io_timing.xdc]
if {![file exists $timing_xdc]} { error "Missing timing XDC: $timing_xdc" }
source [file join $script_dir configure_clg400_profile_xdcs.tcl]
frs_configure_clg400_profile_xdcs $candidate_dir $script_dir $timing_xdc

set reports_dir [file join $candidate_dir reports]
file mkdir $reports_dir
set_property STEPS.PHYS_OPT_DESIGN.ARGS.DIRECTIVE ExploreWithAggressiveHoldFix [get_runs impl_1]
reset_run synth_1
launch_runs synth_1 -jobs 4
wait_on_run synth_1
set synth_status [get_property STATUS [get_runs synth_1]]
puts "BASELINE_SYNTH_STATUS=$synth_status"
if {![string match "*Complete!*" $synth_status]} { error "Baseline synthesis failed." }

reset_run impl_1
launch_runs impl_1 -to_step write_bitstream -jobs 4
wait_on_run impl_1
set impl_status [get_property STATUS [get_runs impl_1]]
puts "BASELINE_IMPL_STATUS=$impl_status"
if {![string match "*Complete!*" $impl_status]} { error "Baseline implementation failed." }

open_run impl_1
report_timing_summary -delay_type min_max -check_timing_verbose -report_unconstrained -max_paths 100 \
  -file [file join $reports_dir baseline_timing.rpt]
report_timing -delay_type min -max_paths 100 -path_type full_clock_expanded \
  -file [file join $reports_dir baseline_hold_paths.rpt]
report_exceptions -coverage -file [file join $reports_dir baseline_exceptions.rpt]
report_clocks -file [file join $reports_dir baseline_clocks.rpt]
report_clock_interaction -file [file join $reports_dir baseline_clock_interaction.rpt]
report_clock_networks -file [file join $reports_dir baseline_clock_networks.rpt]
report_drc -file [file join $reports_dir baseline_drc.rpt]
report_utilization -file [file join $reports_dir baseline_utilization.rpt]
report_power -file [file join $reports_dir baseline_power.rpt]
close_design
puts "BASELINE_BITSTREAM=[get_property DIRECTORY [get_runs impl_1]]/system_top.bit"
puts "BASELINE_REPORTS=$reports_dir"
close_project
