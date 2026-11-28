# Emit a bitstream only from a post-route, post-hold-fix checkpoint after CI's
# full timing/DRC report gate has passed.
set required_env {
  FRS_FINAL_DCP FRS_BITSTREAM_OUT FRS_EVIDENCE_MANIFEST FRS_RUN_ID
  FRS_RUN_ATTEMPT FRS_SOURCE_SHA FRS_TEST_MODE FRS_PROFILE
  FRS_BUILD_STARTED_NS FRS_TIMING_REPORT FRS_DRC_REPORT
  FRS_METHODOLOGY_REPORT FRS_CONSTRAINTS FRS_VENDOR_INPUT_SHA256
  FRS_ADI_INPUT_SHA256
}
foreach name $required_env {
  if {![info exists ::env($name)]} { error "Required bitgen provenance variable $name is not set." }
}
set final_dcp [file normalize $::env(FRS_FINAL_DCP)]
set bitstream_out [file normalize $::env(FRS_BITSTREAM_OUT)]
if {![file isfile $final_dcp]} { error "Final routed checkpoint not found: $final_dcp" }

# Re-verify both provenance and the strict report gate immediately before
# opening the exact checkpoint. The bitgen process cannot silently consume a
# report or DCP from a different run than the one that passed CI's route gate.
set script_dir [file dirname [file normalize [info script]]]
set repo_root [file normalize [file join $script_dir ../..]]
set evidence_verifier [file join $repo_root ci/route_evidence.py]
set route_gate [file join $repo_root ci/check_vivado_route_reports.py]
set evidence_command [list python3 $evidence_verifier verify \
  --manifest [file normalize $::env(FRS_EVIDENCE_MANIFEST)] \
  --run-id $::env(FRS_RUN_ID) \
  --run-attempt $::env(FRS_RUN_ATTEMPT) \
  --source-sha $::env(FRS_SOURCE_SHA) \
  --test-mode $::env(FRS_TEST_MODE) \
  --profile $::env(FRS_PROFILE) \
  --build-started-ns $::env(FRS_BUILD_STARTED_NS) \
  --vendor-input-sha256 $::env(FRS_VENDOR_INPUT_SHA256) \
  --adi-input-sha256 $::env(FRS_ADI_INPUT_SHA256) \
  --timing [file normalize $::env(FRS_TIMING_REPORT)] \
  --drc [file normalize $::env(FRS_DRC_REPORT)] \
  --methodology [file normalize $::env(FRS_METHODOLOGY_REPORT)] \
  --constraints [file normalize $::env(FRS_CONSTRAINTS)] \
  --checkpoint $final_dcp]
if {[catch {exec {*}$evidence_command} evidence_result]} {
  error "Refusing bitgen: route evidence provenance check failed: $evidence_result"
}
puts $evidence_result

set route_gate_summary [file join [file dirname $bitstream_out] bitgen_route_gate.txt]
set gate_command [list python3 $route_gate \
  --timing [file normalize $::env(FRS_TIMING_REPORT)] \
  --drc [file normalize $::env(FRS_DRC_REPORT)] \
  --methodology [file normalize $::env(FRS_METHODOLOGY_REPORT)] \
  --constraints [file normalize $::env(FRS_CONSTRAINTS)] \
  --evidence-manifest [file normalize $::env(FRS_EVIDENCE_MANIFEST)] \
  --run-id $::env(FRS_RUN_ID) \
  --run-attempt $::env(FRS_RUN_ATTEMPT) \
  --source-sha $::env(FRS_SOURCE_SHA) \
  --test-mode $::env(FRS_TEST_MODE) \
  --profile $::env(FRS_PROFILE) \
  --build-started-ns $::env(FRS_BUILD_STARTED_NS) \
  --vendor-input-sha256 $::env(FRS_VENDOR_INPUT_SHA256) \
  --adi-input-sha256 $::env(FRS_ADI_INPUT_SHA256) \
  --checkpoint $final_dcp \
  --summary $route_gate_summary]
if {[catch {exec {*}$gate_command} gate_result]} {
  error "Refusing bitgen: strict routed report gate failed: $gate_result"
}
puts $gate_result

file mkdir [file dirname $bitstream_out]
open_checkpoint $final_dcp
set setup_paths [get_timing_paths -quiet -delay_type max -max_paths 1]
set hold_paths [get_timing_paths -quiet -delay_type min -max_paths 1]
if {[llength $setup_paths] != 1 || [llength $hold_paths] != 1} {
  error "Could not retrieve setup and hold paths from the gated checkpoint."
}
set setup_slack [get_property SLACK [lindex $setup_paths 0]]
set hold_slack [get_property SLACK [lindex $hold_paths 0]]
set hold_acceptance_floor_ns 0.150
puts "BITGEN_SETUP_SLACK_NS=$setup_slack"
puts "BITGEN_HOLD_SLACK_NS=$hold_slack"
puts "BITGEN_HOLD_ACCEPTANCE_FLOOR_NS=$hold_acceptance_floor_ns"
if {$setup_slack < 0.0 || $hold_slack < $hold_acceptance_floor_ns} {
  error "Refusing bitstream from checkpoint with setup=$setup_slack ns and hold=$hold_slack ns; require hold >= $hold_acceptance_floor_ns ns."
}
report_drc -file [file join [file dirname $bitstream_out] bitgen_drc.rpt]
write_bitstream -force $bitstream_out
puts "FRS_BITSTREAM=$bitstream_out"
close_design
