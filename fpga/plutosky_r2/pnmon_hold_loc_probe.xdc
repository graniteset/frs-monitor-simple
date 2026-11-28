# Disposable experiment: colocate one ADI RX PN-monitor capture flop with its
# source ADC register to reduce local rx_clk skew. This is not a timing
# exception and must not be enabled in the production build without review.
set pnmon_hold_cell [get_cells -quiet -hier -filter {NAME =~ *i_rx_channel_0*i_rx_pnmon*adc_pn1_data_d_reg\[10\]}]
if {[llength $pnmon_hold_cell] != 1} {
  error "Expected exactly one RX PN-monitor bit-10 cell for the hold placement probe; found $pnmon_hold_cell"
}
set_property LOC $::env(FRS_HOLD_FIX_LOC) $pnmon_hold_cell
puts "FRS_EXPERIMENTAL_HOLD_CELL=[get_property NAME $pnmon_hold_cell]"
puts "FRS_EXPERIMENTAL_HOLD_LOC=$::env(FRS_HOLD_FIX_LOC)"
