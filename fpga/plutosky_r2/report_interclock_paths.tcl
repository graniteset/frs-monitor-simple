# Read-only report for a specific pair of clocks in an existing routed DCP.
# Usage:
#   FRS_FINAL_DCP=/path/to/routed.dcp \
#   FRS_FROM_CLOCK=clk_div_sel_1_s FRS_TO_CLOCK=clk_fpga_0 \
#     vivado -mode batch -source fpga/plutosky_r2/report_interclock_paths.tcl
foreach variable {FRS_FINAL_DCP FRS_FROM_CLOCK FRS_TO_CLOCK} {
  if {![info exists ::env($variable)] || $::env($variable) eq ""} {
    error "Set $variable before running this read-only report script."
  }
}
set dcp [file normalize $::env(FRS_FINAL_DCP)]
if {![file isfile $dcp] || [file extension $dcp] ne ".dcp"} {
  error "Routed checkpoint not found: $dcp"
}
open_checkpoint $dcp
set from_clock [get_clocks -quiet $::env(FRS_FROM_CLOCK)]
set to_clock [get_clocks -quiet $::env(FRS_TO_CLOCK)]
if {[llength $from_clock] != 1 || [llength $to_clock] != 1} {
  error "Expected exactly one source and destination clock; got from=$from_clock to=$to_clock"
}
set report [file join [file dirname $dcp] "interclock_[file tail $::env(FRS_FROM_CLOCK)]_to_[file tail $::env(FRS_TO_CLOCK)].rpt"]
report_timing -delay_type max -from $from_clock -to $to_clock -max_paths 20 \
  -path_type full_clock_expanded -input_pins -nets -file $report
puts "FRS_INTERCLOCK_REPORT=$report"
close_design
