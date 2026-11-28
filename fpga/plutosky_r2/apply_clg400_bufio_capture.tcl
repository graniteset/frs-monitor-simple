# Create a private ADI IP catalog overlay for the CLG400 source-synchronous RX
# capture experiment. The pinned/staged source catalog is never modified.
#
# Vivado calls this before update_ip_catalog. It splits RX capture clocking:
# BUFIO drives the AD9361 IDDRs, while BUFG continues to drive fabric logic.
#
# This Tcl file intentionally has no Vivado dependencies so its transformations
# can be exercised with tclsh against a disposable copy of the catalog.

proc frs_replace_exact {path old_text new_text expected_count} {
  if {![file isfile $path]} { error "Required ADI source is missing: $path" }
  set input [open $path r]
  set contents [read $input]
  close $input

  set count 0
  set offset 0
  while {1} {
    set found [string first $old_text $contents $offset]
    if {$found < 0} { break }
    incr count
    set offset [expr {$found + [string length $old_text]}]
  }
  if {$count != $expected_count} {
    error "Expected $expected_count occurrence(s) of a pinned ADI source fragment in $path; found $count"
  }

  set rewritten [string map [list $old_text $new_text] $contents]
  set temporary "${path}.frs-tmp-[pid]"
  set output [open $temporary w]
  puts -nonewline $output $rewritten
  close $output
  file rename -force $temporary $path
}

proc frs_make_clg400_bufio_catalog {adi_repo work_root} {
  set adi_repo [file normalize $adi_repo]
  set work_root [file normalize $work_root]
  if {![file isdirectory $adi_repo]} { error "ADI IP catalog not found: $adi_repo" }
  if {![string match "${work_root}/*" $adi_repo]} {
    error "Refusing to modify or copy an ADI catalog outside the disposable work tree: $adi_repo"
  }

  set source_clock_file [file join $adi_repo xilinx common ad_data_clk.v]
  set source_lvds_file [file join $adi_repo axi_ad9361 xilinx axi_ad9361_lvds_if.v]
  set source_pnmon_file [file join $adi_repo axi_ad9361 axi_ad9361_rx_pnmon.v]
  set source_cordic_file [file join $adi_repo common ad_dds_sine_cordic.v]
  foreach required_file [list $source_clock_file $source_lvds_file $source_pnmon_file $source_cordic_file] {
    if {![file isfile $required_file]} {
      error "Required ADI source is missing: $required_file"
    }
  }

  set overlay [file join $work_root "adi_ip_bufio_[clock seconds]_[pid]"]
  if {[file exists $overlay]} { error "Refusing to overwrite existing ADI overlay: $overlay" }
  file copy $adi_repo $overlay

  set clock_file [file join $overlay xilinx common ad_data_clk.v]
  set lvds_file [file join $overlay axi_ad9361 xilinx axi_ad9361_lvds_if.v]
  set pnmon_file [file join $overlay axi_ad9361 axi_ad9361_rx_pnmon.v]
  set cordic_file [file join $overlay common ad_dds_sine_cordic.v]

  frs_replace_exact $clock_file \
    "  output              clk);" \
    "  output              clk,\n  output              clk_io);" 1
  frs_replace_exact $clock_file \
    "  IBUFG i_rx_clk_ibuf (" "  IBUF i_rx_clk_ibuf (" 1
  frs_replace_exact $clock_file \
    "  IBUFGDS i_rx_clk_ibuf (" "  IBUFDS i_rx_clk_ibuf (" 1
  frs_replace_exact $clock_file \
    "  BUFG i_clk_gbuf (" \
    "  // Dedicated regional path for the RX input IDDRs.\n  BUFIO i_rx_clk_bufio (\n    .I (clk_ibuf_s),\n    .O (clk_io));\n\n  BUFG i_clk_gbuf (" 1

  frs_replace_exact $lvds_file \
    "  wire                locked_s;" \
    "  wire                locked_s;\n  wire                l_clk_io;" 1
  frs_replace_exact $lvds_file \
    "    .rx_clk (l_clk)," "    .rx_clk (l_clk_io)," 2
  frs_replace_exact $lvds_file \
    "    .clk (l_clk));" "    .clk (l_clk),\n    .clk_io (l_clk_io));" 1
  frs_replace_exact $lvds_file \
    "    assign l_clk = clk;" \
    "    assign l_clk = clk;\n    assign l_clk_io = clk;" 1

  # The ADI PN monitor has one very short same-rx_clk history path on this
  # board profile. Add a non-inverting LUT1 only on bit 10 of its monitor-only
  # data branch. DONT_TOUCH preserves the physical delay; ADC payload and PN
  # sequence values are unchanged. This is not a timing exception.
  frs_replace_exact $pnmon_file \
    {  wire    [11:0]  adc_pn0_data_i_s;} \
    {  wire    [11:0]  adc_pn0_data_i_s;
  wire    [11:0]  adc_data_i_hold_s;} 1
  frs_replace_exact $pnmon_file \
    {  wire    [23:0]  adc_pn1_data_pn_s;} \
    {  wire    [23:0]  adc_pn1_data_pn_s;

  (* DONT_TOUCH = "TRUE" *) LUT1 #(.INIT(2'b10)) i_pnmon_hold_delay_bit10 (
    .I0 (adc_data_i[10]),
    .O (adc_data_i_hold_s[10]));
  assign adc_data_i_hold_s[9:0] = adc_data_i[9:0];
  assign adc_data_i_hold_s[11] = adc_data_i[11];} 1
  frs_replace_exact $pnmon_file \
    {      adc_pn1_data_d <= adc_data_i;} \
    {      adc_pn1_data_d <= adc_data_i_hold_s;} 1

  # The routed full-system report exposed one remaining -18 ps hold path from
  # the last CORDIC rotation register into sine output bit 5. Preserve the
  # exact Boolean value while adding one LUT delay on that bit only. This is a
  # disposable catalog overlay change, not an XDC exception; it applies to any
  # instance of this shared CORDIC module and is rechecked by full route timing.
  frs_replace_exact $cordic_file \
    {  wire [CORDIC_DW-1:0] y_s       [0:CORDIC_DW-1];} \
    {  wire [CORDIC_DW-1:0] y_s       [0:CORDIC_DW-1];
  wire [CORDIC_DW-1:0] sine_hold_s;} 1
  frs_replace_exact $cordic_file \
    {  // x and y are cos(angle) and sin(angle)} \
    {  // Preserve a short-path delay on the final sine output bit implicated
  // by post-route hold timing. Other output bits are direct and unchanged.
  generate
    if (CORDIC_DW > 5) begin: g_sine_hold_delay
      (* DONT_TOUCH = "TRUE" *) LUT1 #(.INIT(2'b10)) i_sine_hold_delay_bit5 (
        .I0 (y_s[PHASE_DW-1][5]),
        .O (sine_hold_s[5]));
      assign sine_hold_s[CORDIC_DW-1:6] = y_s[PHASE_DW-1][CORDIC_DW-1:6];
      assign sine_hold_s[4:0] = y_s[PHASE_DW-1][4:0];
    end else begin: g_no_sine_hold_delay
      assign sine_hold_s = y_s[PHASE_DW-1];
    end
  endgenerate

  // x and y are cos(angle) and sin(angle)} 1
  frs_replace_exact $cordic_file \
    {    sine <= y_s[PHASE_DW-1];} \
    {    sine <= sine_hold_s;} 1

  return $overlay
}
