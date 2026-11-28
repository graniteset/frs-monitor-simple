# Read-only detailed CDC report for an existing routed checkpoint.
# Run with:
#   FRS_FINAL_DCP=/path/to/frs_impl_hold_fixed.dcp \
#     vivado -mode batch -source fpga/plutosky_r2/report_cdc_details.tcl
if {![info exists ::env(FRS_FINAL_DCP)]} {
  error "Set FRS_FINAL_DCP to a routed checkpoint."
}
if {![file isfile $::env(FRS_FINAL_DCP)]} {
  error "Routed checkpoint not found: $::env(FRS_FINAL_DCP)"
}

open_checkpoint $::env(FRS_FINAL_DCP)
set out_dir [file dirname $::env(FRS_FINAL_DCP)]
report_cdc -details -file [file join $out_dir frs_cdc_details.rpt]
report_clock_interaction -file [file join $out_dir frs_clock_interaction.rpt]
close_design
