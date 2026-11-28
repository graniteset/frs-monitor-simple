# Build a separate FRS receiver variant from a disposable CLG400 vendor XPR.
# This adds a separate FRS audio DMA while preserving the vendor raw-IQ ADC
# DMA path; it does not edit the vendor archive or any SD-card files.
#
# Required environment:
#   FRS_VENDOR_XPR=work/.../frs_clg400_probe.xpr
#   FRS_ADI_IP_REPO=work/.../library
# Optional:
#   FRS_TEST_MODE=0|1 (default 0: live AD9363; 1: on-channel channel-4 FM IQ)

set script_dir [file dirname [file normalize [info script]]]
set repo_root [file normalize [file join $script_dir ../..]]
if {![info exists ::env(FRS_VENDOR_XPR)]} {
  error "Set FRS_VENDOR_XPR to a disposable frs_clg400_probe.xpr under work/."
}
if {![info exists ::env(FRS_ADI_IP_REPO)]} {
  error "Set FRS_ADI_IP_REPO to the staged ADI IP catalog under work/."
}
set source_xpr [file normalize $::env(FRS_VENDOR_XPR)]
set adi_repo [file normalize $::env(FRS_ADI_IP_REPO)]
set work_root [file normalize [file join $repo_root work]]
if {![string match "${work_root}/*" $source_xpr] ||
    [file tail $source_xpr] ne "frs_clg400_probe.xpr"} {
  error "Refusing to modify anything except a frs_clg400_probe.xpr under work/."
}
if {![file isdirectory $adi_repo]} { error "ADI IP repo not found: $adi_repo" }

# Keep the staged ADI catalog immutable and make a per-build overlay for the
# CLG400 RX source-synchronous clock topology. The helper asserts the expected
# legacy ADI source fragments before modifying only the disposable copy.
source [file join $script_dir apply_clg400_bufio_capture.tcl]
set adi_repo [frs_make_clg400_bufio_catalog $adi_repo $work_root]
puts "FRS_ADI_IP_OVERLAY=$adi_repo"

set test_mode 0
if {[info exists ::env(FRS_TEST_MODE)]} {
  set test_mode $::env(FRS_TEST_MODE)
}
if {$test_mode ni {0 1}} { error "FRS_TEST_MODE must be 0 or 1." }

open_project $source_xpr
if {![string match -nocase "xc7z020clg400-*" [get_property PART [current_project]]]} {
  error "Expected an XC7Z020 CLG400 project; found [get_property PART [current_project]]."
}
set_property ip_repo_paths [list $adi_repo] [current_project]
update_ip_catalog -rebuild
source [file join $script_dir add_frs_sources.tcl]

set candidate_dir [file join $work_root frs_clg400_image_[clock seconds]_[pid]]
save_project_as frs_clg400_frs $candidate_dir
set candidate_xpr [file join $candidate_dir frs_clg400_frs.xpr]
close_project

open_project $candidate_xpr
source [file join $script_dir remove_legacy_rx_clock.tcl]
frs_remove_legacy_rx_clock $candidate_dir
set bd_files [get_files -all -quiet -filter {NAME =~ "*/system.bd"}]
if {[llength $bd_files] != 1} { error "Expected one system.bd; got $bd_files" }
set bd_file [lindex $bd_files 0]
open_bd_design $bd_file

# The selected CLG400 legacy project uses IDELAY startup tap 23 and enables
# the SSI clock path. Do not silently build against the unrelated CLG484/R2
# configuration (or a BD whose RX clock bypasses the dedicated I/O path).
set ad9361_cell [get_bd_cells -quiet axi_ad9361]
if {[llength $ad9361_cell] != 1} { error "Expected one axi_ad9361 block-design cell." }
foreach {parameter expected} {ADC_INIT_DELAY 23 USE_SSI_CLK 1} {
  set actual [get_property CONFIG.$parameter $ad9361_cell]
  if {$actual ne $expected} {
    error "CLG400 profile mismatch: axi_ad9361 CONFIG.$parameter=$actual, expected $expected."
  }
}

set required_pins [list \
  axi_ad9361/l_clk \
  axi_ad9361/adc_data_i0 axi_ad9361/adc_data_q0 \
  axi_ad9361/adc_valid_i0 axi_ad9361/adc_valid_q0 \
  axi_ad9361/adc_enable_i0 axi_ad9361/adc_enable_q0 \
  sys_ps7/FCLK_CLK0 sys_rstgen/peripheral_reset \
  sys_rstgen/peripheral_aresetn]
foreach pin $required_pins {
  if {[llength [get_bd_pins -quiet $pin]] != 1} {
    error "Required system.bd pin missing: $pin"
  }
}

set cpack_if [get_bd_intf_pins -quiet util_ad9361_adc_pack/packed_fifo_wr]
set dma_if [get_bd_intf_pins -quiet axi_ad9361_adc_dma/fifo_wr]
if {[llength $cpack_if] != 1 || [llength $dma_if] != 1} {
  error "Could not locate the existing ADC packer-to-DMA FIFO interface."
}
set old_net [get_bd_intf_nets -quiet -of_objects $cpack_if]
if {[llength $old_net] != 1} { error "Expected one packed FIFO interface net." }
set dma_fifo_clk [get_bd_pins axi_ad9361_adc_dma/fifo_wr_clk]
set old_clk_net [get_bd_nets -quiet -of_objects $dma_fifo_clk]
if {[llength $old_clk_net] != 1} { error "Expected one existing DMA FIFO clock net." }

# Keep the vendor raw-IQ path and protocol intact. Its 64-bit data bus gets a
# transparent two-LUT, zero-latency hold-margin buffer; enable/sync/overflow/
# transfer-request semantics and the vendor ADC-DMAC endpoint remain unchanged.
# FRS audio gets an independent DMAC below.
proc frs_bd_pin_paths {objects} {
  set paths {}
  foreach object $objects {
    lappend paths [string trimleft [get_property PATH $object] /]
  }
  return [lsort $paths]
}
proc frs_assert_intf_endpoints {label net expected_paths} {
  if {[llength $net] != 1} { error "$label must have exactly one interface net; found $net" }
  set actual [frs_bd_pin_paths [get_bd_intf_pins -quiet -of_objects $net]]
  if {$actual ne [lsort $expected_paths]} {
    error "$label endpoints changed: expected [lsort $expected_paths], found $actual"
  }
}
proc frs_assert_pin_net_endpoints {label net expected_paths} {
  if {[llength $net] != 1} { error "$label must have exactly one net; found $net" }
  set actual [frs_bd_pin_paths [get_bd_pins -quiet -of_objects $net]]
  if {$actual ne [lsort $expected_paths]} {
    error "$label endpoints changed: expected [lsort $expected_paths], found $actual"
  }
}
frs_assert_intf_endpoints "Vendor raw-IQ FIFO route before hold buffer" $old_net \
  {util_ad9361_adc_pack/packed_fifo_wr axi_ad9361_adc_dma/fifo_wr}
set raw_fifo_clk_endpoints [frs_bd_pin_paths [get_bd_pins -quiet -of_objects $old_clk_net]]
foreach required_clock_endpoint {util_ad9361_divclk/clk_out axi_ad9361_adc_dma/fifo_wr_clk} {
  if {[lsearch -exact $raw_fifo_clk_endpoints $required_clock_endpoint] < 0} {
    error "Vendor raw-IQ FIFO clock lacks expected endpoint $required_clock_endpoint: $raw_fifo_clk_endpoints"
  }
}

# Add bounded combinational delay only to the raw-IQ DATA bus. This targets
# the observed cpack-register-to-ADC-DMAC-BRAM hold path without adding sample
# latency or changing the vendor FIFO write handshake.
disconnect_bd_intf_net $old_net $cpack_if $dma_if
set hold_delay [create_bd_cell -type module -reference frs_fifo_wr_hold_delay frs_raw_iq_hold_delay]
set hold_in [get_bd_intf_pins -quiet $hold_delay/fifo_wr_in]
set hold_out [get_bd_intf_pins -quiet $hold_delay/fifo_wr_out]
if {[llength $hold_in] != 1 || [llength $hold_out] != 1} {
  error "The raw-IQ hold-buffer module did not expose both fifo_wr interfaces."
}
connect_bd_intf_net $cpack_if $hold_in
connect_bd_intf_net $hold_out $dma_if
frs_assert_intf_endpoints "Vendor raw-IQ FIFO source-to-delay route" \
  [get_bd_intf_nets -quiet -of_objects $cpack_if] \
  {util_ad9361_adc_pack/packed_fifo_wr frs_raw_iq_hold_delay/fifo_wr_in}
frs_assert_intf_endpoints "Vendor raw-IQ FIFO delay-to-DMAC route" \
  [get_bd_intf_nets -quiet -of_objects $dma_if] \
  {frs_raw_iq_hold_delay/fifo_wr_out axi_ad9361_adc_dma/fifo_wr}

# The staged ADI ZC702/CLG400 BD uses this AXI-Lite map and HP1 SmartConnect
# topology. Require those exact resources so a different base design cannot
# silently acquire an overlapping or disconnected FRS DMA route.
set cpu_interconnect [get_bd_cells -quiet axi_cpu_interconnect]
set hp1_interconnect [get_bd_cells -quiet axi_hp1_interconnect]
if {[llength $cpu_interconnect] != 1 || [llength $hp1_interconnect] != 1} {
  error "Expected the vendor AXI-Lite and HP1 SmartConnect cells."
}
if {[get_property CONFIG.NUM_MI $cpu_interconnect] != 9 ||
    [get_property CONFIG.NUM_SI $hp1_interconnect] != 1} {
  error "Unexpected vendor interconnect topology; refusing speculative FRS DMA wiring."
}
set frs_control_base 0x7c440000
set frs_control_size 0x1000
set frs_status_base 0x7c450000
set frs_status_size 0x1000
set cpu_addr_space [get_bd_addr_spaces -quiet sys_ps7/Data]
if {[llength $cpu_addr_space] != 1} { error "Could not locate the PS7 CPU address space." }
set frs_control_end [expr {$frs_control_base + $frs_control_size}]
foreach mapped_segment [get_bd_addr_segs -quiet -of_objects $cpu_addr_space] {
  set mapped_offset_text [get_property OFFSET $mapped_segment]
  set mapped_range_text [get_property RANGE $mapped_segment]
  if {[scan $mapped_offset_text %i mapped_start] != 1 ||
      [scan $mapped_range_text %i mapped_range] != 1} {
    error "Could not parse existing PS address segment $mapped_segment ($mapped_offset_text, $mapped_range_text)."
  }
  if {$frs_control_base < ($mapped_start + $mapped_range) &&
      $mapped_start < $frs_control_end} {
    error "FRS DMA control window overlaps existing segment $mapped_segment at $mapped_offset_text/$mapped_range_text."
  }
  if {$frs_status_base < ($mapped_start + $mapped_range) &&
      $mapped_start < ($frs_status_base + $frs_status_size)} {
    error "FRS status window overlaps existing segment $mapped_segment at $mapped_offset_text/$mapped_range_text."
  }
}

set bridge [create_bd_cell -type module -reference frs_ad9361_dma_bridge frs_capture_bridge]
set frs_status [create_bd_cell -type module -reference frs_status_axi_lite frs_status]
set frs_dma [create_bd_cell -type ip -vlnv analog.com:user:axi_dmac:1.0 frs_audio_dma]
set_property -dict [list \
  CONFIG.DMA_TYPE_SRC 2 \
  CONFIG.DMA_TYPE_DEST 0 \
  CONFIG.CYCLIC 0 \
  CONFIG.SYNC_TRANSFER_START 1 \
  CONFIG.AXI_SLICE_SRC 0 \
  CONFIG.AXI_SLICE_DEST 0 \
  CONFIG.DMA_2D_TRANSFER 0 \
  CONFIG.DMA_DATA_WIDTH_SRC 64 \
  CONFIG.DMA_DATA_WIDTH_DEST 64 \
  CONFIG.DMA_AXI_PROTOCOL_DEST 1] $frs_dma
set adc_rstgen [create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 frs_adc_rstgen]
set clocks_locked [create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant:1.1 frs_clocks_locked]
set_property CONFIG.CONST_WIDTH 1 $clocks_locked
set_property CONFIG.CONST_VAL 1 $clocks_locked
set_property CONFIG.TEST_MODE $test_mode $bridge
# Infer this CDC storage as AMD's hardened async block-RAM FIFO. The raw IQ
# ADC-DMA route above remains the vendor path and is intentionally untouched.
set_property CONFIG.RX_FIFO_USE_XPM 1 $bridge
foreach {param relpath} [list \
  DDC_TAPS fpga/coeffs/subband_q17.memh \
  NCO_TAPS fpga/coeffs/nco_q15_quarter.memh \
  BAND1_MAP fpga/coeffs/channel_map_band1.memh \
  BAND2_MAP fpga/coeffs/channel_map_band2.memh \
  PFB_TAPS fpga/coeffs/channel_modulated_q17.memh \
  AUDIO_TAPS fpga/coeffs/audio_q17.memh] {
  set absolute [file normalize [file join $repo_root $relpath]]
  if {![file exists $absolute]} { error "Missing coefficient file: $absolute" }
  set_property CONFIG.$param $absolute $bridge
}
set test_sine_lut [file normalize [file join $repo_root fpga/coeffs/test_sine_q15_1024.memh]]
if {![file exists $test_sine_lut]} { error "Missing test sine ROM: $test_sine_lut" }
set_property CONFIG.TEST_SINE_LUT $test_sine_lut $bridge

# The AD9361 user ports run on l_clk and cannot accept backpressure. The DSP
# and the DMAC FIFO writer use FCLK0=100 MHz. The bridge contains the async FIFO.
# Create a reset-release synchronizer for the source-synchronous ADC clock
# domain. Feeding the FCLK0 reset directly to adc_resetn is unsafe: that reset
# deasserts on FCLK0, not axi_ad9361/l_clk. Its assertion is used as the
# external reset request; proc_sys_reset synchronizes release to the local RX
# clock before the bridge sees it. The bridge's own two-flop synchronizer is
# retained as additional local reset conditioning.
connect_bd_net [get_bd_pins axi_ad9361/l_clk] \
  [get_bd_pins frs_adc_rstgen/slowest_sync_clk]
connect_bd_net [get_bd_pins sys_rstgen/peripheral_reset] \
  [get_bd_pins frs_adc_rstgen/ext_reset_in]
connect_bd_net [get_bd_pins frs_clocks_locked/dout] \
  [get_bd_pins sys_rstgen/dcm_locked] \
  [get_bd_pins frs_adc_rstgen/dcm_locked]
foreach {source_port bridge_port} [list \
  axi_ad9361/l_clk adc_clk \
  axi_ad9361/adc_data_i0 adc0_word \
  axi_ad9361/adc_data_q0 adc1_word \
  axi_ad9361/adc_valid_i0 valid0 \
  axi_ad9361/adc_valid_q0 valid1 \
  axi_ad9361/adc_enable_i0 enable0 \
  axi_ad9361/adc_enable_q0 enable1 \
  sys_ps7/FCLK_CLK0 dsp_clk \
  frs_adc_rstgen/peripheral_aresetn adc_resetn \
  sys_rstgen/peripheral_aresetn dsp_resetn] {
  connect_bd_net [get_bd_pins $source_port] [get_bd_pins $bridge/$bridge_port]
}

# FRS audio uses its own FIFO-source DMAC. Leave `cpack_if`, `dma_if`, and the
# original FIFO clock net completely untouched above: the stock raw-IQ capture
# remains connected to axi_ad9361_adc_dma exactly as in the vendor BD.
set frs_dma_fifo_clk [get_bd_pins frs_audio_dma/fifo_wr_clk]
set frs_dma_fifo_clk_net [get_bd_nets -quiet -of_objects $frs_dma_fifo_clk]
if {[llength $frs_dma_fifo_clk_net]} { error "New FRS DMAC FIFO clock was unexpectedly connected already." }
connect_bd_net [get_bd_pins sys_ps7/FCLK_CLK0] $frs_dma_fifo_clk
connect_bd_intf_net [get_bd_intf_pins $bridge/fifo_wr] \
  [get_bd_intf_pins frs_audio_dma/fifo_wr]

# Match the ADI `ad_cpu_interconnect` behavior: append the new control slave
# after the vendor's nine MI slots, with the next 4 KiB-aligned slot.
set_property CONFIG.NUM_MI 10 $cpu_interconnect
set cpu_frs_axi [get_bd_intf_pins -quiet axi_cpu_interconnect/M09_AXI]
if {[llength $cpu_frs_axi] != 1} { error "AXI-Lite M09 was not created for the FRS DMAC." }
connect_bd_intf_net $cpu_frs_axi [get_bd_intf_pins frs_audio_dma/s_axi]
connect_bd_net [get_bd_pins sys_ps7/FCLK_CLK0] \
  [get_bd_pins axi_cpu_interconnect/M09_ACLK] \
  [get_bd_pins frs_audio_dma/s_axi_aclk]
connect_bd_net [get_bd_pins sys_rstgen/peripheral_aresetn] \
  [get_bd_pins axi_cpu_interconnect/M09_ARESETN] \
  [get_bd_pins frs_audio_dma/s_axi_aresetn]
set frs_control_segment [get_bd_addr_segs -quiet frs_audio_dma/s_axi/axi_lite]
if {[llength $frs_control_segment] != 1} {
  error "Could not locate the FRS DMAC AXI-Lite address block."
}
set frs_control_range [get_property RANGE $frs_control_segment]
if {[scan $frs_control_range %i frs_control_range_value] != 1} {
  error "Could not parse FRS DMAC AXI-Lite range $frs_control_range."
}
if {$frs_control_range_value < $frs_control_size} { set frs_control_range_value $frs_control_size }
create_bd_addr_seg -range $frs_control_range_value -offset $frs_control_base \
  $cpu_addr_space $frs_control_segment SEG_data_frs_audio_dma

# Add a read-only sticky error/status register at the next 4 KiB-aligned
# AXI-Lite slot. Status input events are latched in their source clock domain
# and cross independently through per-bit synchronizers in the peripheral.
set_property CONFIG.NUM_MI 11 $cpu_interconnect
set cpu_status_axi [get_bd_intf_pins -quiet axi_cpu_interconnect/M10_AXI]
if {[llength $cpu_status_axi] != 1} { error "AXI-Lite M10 was not created for FRS status." }
connect_bd_intf_net $cpu_status_axi [get_bd_intf_pins frs_status/S_AXI]
connect_bd_net [get_bd_pins sys_ps7/FCLK_CLK0] \
  [get_bd_pins axi_cpu_interconnect/M10_ACLK] \
  [get_bd_pins frs_status/s_axi_aclk] \
  [get_bd_pins frs_status/dsp_clk]
connect_bd_net [get_bd_pins sys_rstgen/peripheral_aresetn] \
  [get_bd_pins axi_cpu_interconnect/M10_ARESETN] \
  [get_bd_pins frs_status/s_axi_aresetn] \
  [get_bd_pins frs_status/dsp_resetn]
connect_bd_net [get_bd_pins axi_ad9361/l_clk] [get_bd_pins frs_status/adc_clk]
connect_bd_net [get_bd_pins frs_adc_rstgen/peripheral_aresetn] \
  [get_bd_pins frs_status/adc_resetn]
connect_bd_net [get_bd_pins frs_capture_bridge/status_adc_events] \
  [get_bd_pins frs_status/adc_events]
connect_bd_net [get_bd_pins frs_capture_bridge/status_dsp_events] \
  [get_bd_pins frs_status/dsp_events]
set frs_status_interface [get_bd_intf_pins -quiet frs_status/S_AXI]
if {[llength $frs_status_interface] != 1} {
  error "Could not locate the FRS status AXI-Lite interface pin."
}
set frs_status_segment [get_bd_addr_segs -quiet -of_objects $frs_status_interface]
if {[llength $frs_status_segment] != 1} {
  error "Expected one address block on frs_status/S_AXI, found: $frs_status_segment"
}
set frs_status_range [get_property RANGE $frs_status_segment]
if {[scan $frs_status_range %i frs_status_range_value] != 1} {
  error "Could not parse FRS status AXI-Lite range $frs_status_range."
}
if {$frs_status_range_value < $frs_status_size} { set frs_status_range_value $frs_status_size }
create_bd_addr_seg -range $frs_status_range_value -offset $frs_status_base \
  $cpu_addr_space $frs_status_segment SEG_data_frs_status

# Match the canonical ADI `ad_mem_hp0_interconnect` helper pattern. HP0 is not
# currently used by this Zynq-7020 BD, so enable it and create a dedicated
# SmartConnect: FRS DMA -> S00_AXI/M00_AXI -> PS S_AXI_HP0 -> DDR. The raw-IQ
# DMA remains on the original HP1 route. HP0 is an internal PS/PL port, so no
# package pins or board-specific constraints are implied by enabling it.
set ps7 [get_bd_cells -quiet sys_ps7]
set_property CONFIG.PCW_USE_S_AXI_HP0 1 $ps7
set hp0_if [get_bd_intf_pins -quiet sys_ps7/S_AXI_HP0]
set hp0_clk [get_bd_pins -quiet sys_ps7/S_AXI_HP0_ACLK]
if {[llength $hp0_if] != 1 || [llength $hp0_clk] != 1} {
  error "PS7 HP0 interface/clock was not exposed by CONFIG.PCW_USE_S_AXI_HP0."
}
if {[llength [get_bd_cells -quiet axi_hp0_interconnect]] != 0} {
  error "The source BD unexpectedly contains an existing HP0 interconnect."
}
set hp0_interconnect [create_bd_cell -type ip -vlnv xilinx.com:ip:smartconnect:1.0 axi_hp0_interconnect]
set_property -dict [list CONFIG.NUM_MI 1 CONFIG.NUM_SI 1] $hp0_interconnect
connect_bd_intf_net [get_bd_intf_pins axi_hp0_interconnect/M00_AXI] $hp0_if
connect_bd_intf_net [get_bd_intf_pins frs_audio_dma/m_dest_axi] \
  [get_bd_intf_pins axi_hp0_interconnect/S00_AXI]
connect_bd_net [get_bd_pins sys_ps7/FCLK_CLK0] \
  $hp0_clk \
  [get_bd_pins axi_hp0_interconnect/aclk] \
  [get_bd_pins frs_audio_dma/m_dest_axi_aclk]
connect_bd_net [get_bd_pins sys_rstgen/peripheral_aresetn] \
  [get_bd_pins axi_hp0_interconnect/aresetn] \
  [get_bd_pins frs_audio_dma/m_dest_axi_aresetn]
set hp0_ddr_segment [get_bd_addr_segs -quiet sys_ps7/S_AXI_HP0/HP0_DDR_LOWOCM]
if {[llength $hp0_ddr_segment] != 1} { error "Could not locate the PS7 HP0 DDR address segment." }
assign_bd_address $hp0_ddr_segment

# In14 is unused in the source BD; keep all existing interrupt assignments
# unchanged and route the new DMAC to that free PS7 F2P input.
set frs_irq_pin [get_bd_pins -quiet sys_concat_intc/In14]
if {[llength $frs_irq_pin] != 1 ||
    [llength [get_bd_nets -quiet -of_objects $frs_irq_pin]] != 0} {
  error "PS7 fabric interrupt input 14 is not free in the source BD."
}
connect_bd_net [get_bd_pins frs_audio_dma/irq] $frs_irq_pin

# Fail closed if either data route, either AXI destination, address map, or
# raw-IQ clock has drifted from the required independent-path architecture.
frs_assert_intf_endpoints "Vendor raw-IQ FIFO source-to-delay route after FRS integration" \
  [get_bd_intf_nets -quiet -of_objects $cpack_if] \
  {util_ad9361_adc_pack/packed_fifo_wr frs_raw_iq_hold_delay/fifo_wr_in}
frs_assert_intf_endpoints "Vendor raw-IQ FIFO delay-to-DMAC route after FRS integration" \
  [get_bd_intf_nets -quiet -of_objects $dma_if] \
  {frs_raw_iq_hold_delay/fifo_wr_out axi_ad9361_adc_dma/fifo_wr}
frs_assert_intf_endpoints "FRS audio FIFO-to-DMAC route" \
  [get_bd_intf_nets -quiet -of_objects [get_bd_intf_pins frs_capture_bridge/fifo_wr]] \
  {frs_capture_bridge/fifo_wr frs_audio_dma/fifo_wr}
if {[get_bd_nets -quiet -of_objects $dma_fifo_clk] ne $old_clk_net} {
  error "Vendor raw-IQ DMA FIFO clock net was replaced."
}
frs_assert_pin_net_endpoints "Vendor raw-IQ DMA FIFO clock" $old_clk_net $raw_fifo_clk_endpoints
frs_assert_intf_endpoints "FRS audio DMA-to-HP0 route" \
  [get_bd_intf_nets -quiet -of_objects [get_bd_intf_pins frs_audio_dma/m_dest_axi]] \
  {frs_audio_dma/m_dest_axi axi_hp0_interconnect/S00_AXI}
frs_assert_intf_endpoints "HP0-to-PS7 memory route" \
  [get_bd_intf_nets -quiet -of_objects [get_bd_intf_pins sys_ps7/S_AXI_HP0]] \
  {axi_hp0_interconnect/M00_AXI sys_ps7/S_AXI_HP0}
if {![string is true -strict [get_property CONFIG.PCW_USE_S_AXI_HP0 $ps7]] &&
    [get_property CONFIG.PCW_USE_S_AXI_HP0 $ps7] ne "1"} {
  error "PS7 HP0 is not enabled in the final FRS BD."
}
if {[get_bd_intf_nets -quiet -of_objects [get_bd_intf_pins frs_audio_dma/s_axi]] eq ""} {
  error "FRS DMA control interface is not connected to the CPU interconnect."
}
if {[get_bd_intf_nets -quiet -of_objects [get_bd_intf_pins frs_status/S_AXI]] eq ""} {
  error "FRS status AXI-Lite interface is not connected to the CPU interconnect."
}
set frs_dma_ddr_segments [get_bd_addr_segs -quiet -of_objects \
  [get_bd_addr_spaces -quiet [get_bd_intf_pins frs_audio_dma/m_dest_axi]]]
if {[llength $frs_dma_ddr_segments] == 0} {
  error "FRS DMA memory writer has no assigned DDR address window."
}
puts "FRS_DMA_CONTROL_BASE=0x7c440000"
puts "FRS_STATUS_BASE=0x7c450000"
puts "FRS_STATUS_ABI=read-only sticky error flags at offset 0"
puts "FRS_DMA_HP_PORT=HP0 (dedicated SmartConnect)"
puts "FRS_DMA_IRQ_F2P_INDEX=14"

validate_bd_design
save_bd_design

# The vendor project arrives with AXI_AD9361 output products generated from
# its unmodified IP catalog. Merely adding our private catalog overlay to
# ip_repo_paths does not invalidate that already-generated OOC checkpoint.
# AXI_AD9361 is a nested IP owned by system.bd. Vivado rejects resetting that
# XCI directly (Nested sub-designs can only be reset by their parent). Reset
# and regenerate the parent BD in this disposable candidate instead; this
# invalidates its child IP products and forces them to be rebuilt against the
# private overlay catalog without editing vendor source inputs.
reset_target all [get_files $bd_file]
generate_target all [get_files $bd_file]

# Assert the generated sources consumed by the candidate's synthesis products
# came from the BUFIO overlay. Inspect the .gen source tree (not .ip_user_files,
# which is a separate client/export copy and can remain stale after generation).
# Also confirm the generated AXI_AD9361 component metadata points at these
# exact files. This fails closed before synth/route while leaving vendor inputs
# untouched.
set ip_shared_dir [file join $candidate_dir frs_clg400_frs.gen sources_1 bd system ipshared]
set generated_clock_files [concat \
  [glob -nocomplain [file join $ip_shared_dir * ad_data_clk.v]] \
  [glob -nocomplain [file join $ip_shared_dir * * ad_data_clk.v]]]
set generated_lvds_files [concat \
  [glob -nocomplain [file join $ip_shared_dir * axi_ad9361_lvds_if.v]] \
  [glob -nocomplain [file join $ip_shared_dir * * axi_ad9361_lvds_if.v]]]
if {[llength $generated_clock_files] != 1} {
  error "Expected one generated ADI clock source in synthesis outputs under $ip_shared_dir; found: $generated_clock_files"
}
if {[llength $generated_lvds_files] != 1} {
  error "Expected one generated AXI_AD9361 LVDS source in synthesis outputs under $ip_shared_dir; found: $generated_lvds_files"
}
set generated_clock_file [lindex $generated_clock_files 0]
set generated_lvds_file [lindex $generated_lvds_files 0]
set component_xml [file join $candidate_dir frs_clg400_frs.gen sources_1 bd system ip system_axi_ad9361_0 system_axi_ad9361_0.xml]
if {![file isfile $component_xml]} {
  error "Generated AXI_AD9361 synthesis metadata is missing: $component_xml"
}
set xml_fd [open $component_xml r]
set component_description [read $xml_fd]
close $xml_fd
foreach generated_source [list $generated_clock_file $generated_lvds_file] {
  set source_relative [string range $generated_source [expr {[string length $ip_shared_dir] + 1}] end]
  set metadata_reference "../../ipshared/$source_relative"
  if {[string first $metadata_reference $component_description] < 0} {
    error "Generated AXI_AD9361 metadata does not reference synthesis source $generated_source"
  }
}
set clock_fd [open $generated_clock_file r]
set clock_source [read $clock_fd]
close $clock_fd
set lvds_fd [open $generated_lvds_file r]
set lvds_source [read $lvds_fd]
close $lvds_fd
set bufio_count [regexp -all -- {(?m)^\s*BUFIO\s+i_rx_clk_bufio\s*\(} $clock_source]
set clk_io_port_count [regexp -all -- {(?m)^\s*output\s+clk_io\s*\);} $clock_source]
set rx_clk_io_count [regexp -all -- {\.rx_clk\s*\(\s*l_clk_io\s*\)} $lvds_source]
set stale_rx_clk_count [regexp -all -- {\.rx_clk\s*\(\s*l_clk\s*\)} $lvds_source]
if {$bufio_count != 1 || $clk_io_port_count != 1 ||
    $rx_clk_io_count != 2 || $stale_rx_clk_count != 0} {
  error "Generated AXI_AD9361 sources do not use the required BUFIO RX capture clock: BUFIO=$bufio_count clk_io_ports=$clk_io_port_count RX_l_clk_io=$rx_clk_io_count RX_l_clk=$stale_rx_clk_count"
}
puts "Verified generated AXI_AD9361 RX IDDRs use the BUFIO capture clock."
update_compile_order -fileset sources_1

# Disable the unrelated ZC702 package-pin map, retain the CLG400 board pins,
# and add the current provisional radio timing model for reporting.
set zc702_xdcs [get_files -all -quiet -filter {NAME =~ "*projects/common/zc702/zc702_system_constr.xdc"}]
if {[llength $zc702_xdcs] != 1} { error "Expected one generic ZC702 XDC." }
set_property IS_ENABLED false $zc702_xdcs
set timing_xdc [file join $script_dir clg400_ad936x_provisional_io_timing.xdc]
if {[info exists ::env(FRS_TIMING_XDC)] && $::env(FRS_TIMING_XDC) ne ""} {
  set timing_xdc [file normalize $::env(FRS_TIMING_XDC)]
}
source [file join $script_dir configure_clg400_profile_xdcs.tcl]
frs_configure_clg400_profile_xdcs $candidate_dir $script_dir $timing_xdc

set out_dir [file join $candidate_dir reports]
file mkdir $out_dir
reset_run synth_1
launch_runs synth_1 -jobs 4
wait_on_run synth_1
set synth_status [get_property STATUS [get_runs synth_1]]
puts "FRS_SYNTH_STATUS=$synth_status"
if {![string match "*Complete!*" $synth_status]} { error "FRS synthesis failed." }
open_run synth_1
report_utilization -file [file join $out_dir frs_synth_utilization.rpt]
report_timing_summary -check_timing_verbose -file [file join $out_dir frs_synth_timing.rpt]
close_design

reset_run impl_1
# This is a physical hold repair pass, not an XDC exception or min-delay
# relaxation. It lets Vivado add routing/LUT delay on genuine hold paths.
set_property STEPS.PHYS_OPT_DESIGN.ARGS.DIRECTIVE ExploreWithHoldFix [get_runs impl_1]
launch_runs impl_1 -to_step route_design -jobs 4
wait_on_run impl_1
set impl_status [get_property STATUS [get_runs impl_1]]
puts "FRS_IMPL_STATUS=$impl_status"
if {![string match "*route_design Complete*" $impl_status]} { error "FRS place/route failed." }
open_run impl_1
# Repair actual routed hold paths before producing the signoff reports. The
# workflow performs its complete fail-closed parser gate before bitgen.
# The receiver captures an external DDR data clock and retains the ADI TX
# datapath even in RX-only monitor mode. Use aggressive post-route hold repair
# for these short same-clock paths. Ask for an extra 300 ps of hold
# margin during repair, then remove only that temporary optimizer target before
# producing the final reports. The acceptance gate therefore measures the
# repaired physical design against the original timing constraints and requires
# at least 150 ps of final worst-hold margin for repeatability. The routed
# worst paths are in the divided ADC-DMA clocks, so target those exact generated
# clocks as well as rx_clk; fail closed if any expected clock is absent/ambiguous.
set hold_repair_clock_names [list rx_clk clk_div_sel_0_s clk_div_sel_1_s]
set hold_repair_clocks {}
foreach hold_clock_name $hold_repair_clock_names {
  set hold_clock_objects [get_clocks -quiet $hold_clock_name]
  if {[llength $hold_clock_objects] != 1} {
    error "Expected exactly one $hold_clock_name before post-route hold repair; found $hold_clock_objects."
  }
  lappend hold_repair_clocks [lindex $hold_clock_objects 0]
}
set hold_repair_target_ns 0.300
set hold_acceptance_floor_ns 0.150
set pre_repair_hold_paths [get_timing_paths -quiet -delay_type min -max_paths 1]
if {[llength $pre_repair_hold_paths] == 0} {
  error "Could not obtain pre-repair hold timing path."
}
set pre_repair_hold_slack [get_property SLACK [lindex $pre_repair_hold_paths 0]]
puts "FRS_HOLD_SLACK_BEFORE_REPAIR_NS=$pre_repair_hold_slack"
foreach hold_clock $hold_repair_clocks {
  set_clock_uncertainty -hold $hold_repair_target_ns $hold_clock
}
set repair_hold_paths [get_timing_paths -quiet -delay_type min -max_paths 1]
if {[llength $repair_hold_paths] == 0} {
  error "Could not obtain hold timing path under temporary repair target."
}
set repair_hold_slack [get_property SLACK [lindex $repair_hold_paths 0]]
puts "FRS_HOLD_SLACK_WITH_REPAIR_TARGET_NS=$repair_hold_slack"
phys_opt_design -aggressive_hold_fix
foreach hold_clock $hold_repair_clocks {
  set_clock_uncertainty -hold 0.000 $hold_clock
}
set setup_paths [get_timing_paths -quiet -delay_type max -max_paths 1]
set hold_paths [get_timing_paths -quiet -delay_type min -max_paths 1]
if {[llength $setup_paths] == 0 || [llength $hold_paths] == 0} {
  error "Could not obtain final setup and hold paths after post-route hold repair."
}
set setup_slack [get_property SLACK [lindex $setup_paths 0]]
set hold_slack [get_property SLACK [lindex $hold_paths 0]]
puts "FRS_SETUP_SLACK_NS=$setup_slack"
puts "FRS_HOLD_SLACK_NS=$hold_slack"
puts "FRS_HOLD_ACCEPTANCE_FLOOR_NS=$hold_acceptance_floor_ns"
report_timing_summary -check_timing_verbose -report_unconstrained -max_paths 50 \
  -file [file join $out_dir frs_impl_timing.rpt]
report_bus_skew -warn_on_violation -file [file join $out_dir frs_impl_bus_skew.rpt]
report_drc -file [file join $out_dir frs_impl_drc.rpt]
report_methodology -file [file join $out_dir frs_impl_methodology.rpt]
report_utilization -file [file join $out_dir frs_impl_utilization.rpt]
# Retain detailed CDC and clock-interaction diagnostics with every licensed
# routed candidate. These are review artifacts, not an automatic blanket
# waiver or failure gate: vendor CDC classifications need source-level review.
report_cdc -details -file [file join $out_dir frs_cdc_details.rpt]
report_clock_interaction -file [file join $out_dir frs_clock_interaction.rpt]
# Vivado's default report_power is vectorless unless representative switching
# activity is supplied. This is a rough synthesis-based estimate, not measured
# board power; SAIF/VCD or set_switching_activity data is still needed for a
# useful signal-chain estimate.
set power_note [open [file join $out_dir frs_impl_power_method.txt] w]
puts $power_note "Vectorless, rough Vivado estimate; not measured board power. Supply representative SAIF/VCD or set_switching_activity data for a signal-chain estimate."
close $power_note
puts "FRS_POWER_ESTIMATE_TYPE=vectorless rough estimate; not measured board power; SAIF/VCD or set_switching_activity needed for representative signal-chain activity."
report_power -file [file join $out_dir frs_impl_power.rpt]
set routed_dcp [file join $out_dir frs_impl_hold_fixed.dcp]
write_checkpoint -force $routed_dcp
puts "FRS_ROUTED_DCP=$routed_dcp"
puts "FRS_CANDIDATE_XPR=$candidate_xpr"
if {$setup_slack < 0.0 || $hold_slack < $hold_acceptance_floor_ns} {
  error "Refusing routed FRS candidate: setup=$setup_slack ns hold=$hold_slack ns; require hold >= $hold_acceptance_floor_ns ns. Diagnostic reports and DCP were saved."
}
close_design

puts "FRS_CAPTURE_FORMAT=two 21-bit channel/audio records per 64-bit DMA word; count=2 in bits 63:62"
close_project
