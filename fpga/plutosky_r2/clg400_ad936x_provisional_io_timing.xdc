# Provisional CLG400 AD9363 source-synchronous timing constraints.
#
# The inherited CLG400 system_constr.xdc supplies the verified package pins.
# The primary rx_clk clock is declared in clg400_rx_clock_early.xdc so it is
# available to ADI's generated-clock constraints. This late file supplies the
# profile I/O timing and PS/RX clock relationship; it is not a replacement pin
# map.
#
# Assumptions for this first hardware experiment:
#   * This is the locked FRS profile: 6.4 MS/s complex sample rate in 2R2T
#     LVDS mode. ADI's 2R2T interface ratio is DATA_CLK=4*sample-rate, so the
#     input clock is 25.6 MHz (39.0625 ns nominal period; rounded to the
#     1 ps XDC quantum). The clock-only EARLY XDC replaces the inherited
#     maximum-rate 250 MHz clock constraint in the disposable profile copy.
#   * AD9363 Rev.D, Table 12 (LVDS): RX data tDDRX is 0..1.5 ns and
#     RX_FRAME tDDDV is 0..1.0 ns.  Keep RX_FRAME's distinct, tighter range.
#   * The FRS receive-only overlay pins RX clock/data delay to 0/4 and sets
#     digital-interface-tune-skip-mode=2 (SKIP_ALL). The pinned ADI driver then
#     restores the Device Tree delay values rather than sweeping RX phase.
#     Model data-minus-clock as [3,5] LSB, a +/-1-LSB sensitivity interval
#     around the configured value 4. This is an experiment margin, not a
#     guaranteed silicon/PVT characterization; verify register 0x006 readback
#     and PRBS operation on the board before deployment. TX remains 0/9 at the
#     radio and is constrained separately below.
#   * The CLG400 BD sets ADC_INIT_DELAY=23. ADI loads this tap count into all
#     seven RX IDELAYE2 inputs, including RX_FRAME, after IDELAYCTRL locks. The
#     PL taps at 23. This model assumes no later software write to the radio
#     phase or ADC delay-control registers. If the debugfs digital-tune/IODELAY
#     controls or another client changes those registers, this XDC no longer
#     represents the implementation and STA is non-signoff.
#     A nominal 78 ps/tap at the 200 MHz IDELAYCTRL reference is used here only
#     to represent the initial tap; verify actual calibrated tap delay and PVT
#     spread in the selected part before any signoff claim.
#   * Unmeasured board data-vs-clock route skew is provisionally bounded at
#     +/-0.25 ns. Replace this with PCB extraction or measured margin later.
#   * The positive RX differential inputs are timed; the paired negative RX
#     ports feed the other leg of the same LVDS input buffer. Both positive
#     and negative TX output ports are explicitly constrained below.
#
# This is a profile-bound provisional model, not signoff. It does not model
# package/board PVT uncertainty, clock jitter, measured lane skew, or runtime
# changes to radio/PL delays. The fixed radio phase and +/-1-LSB envelope are
# experimental pending on-board PRBS/readback and measurement. Do not treat
# positive slack as final signoff.

set assumed_board_skew_ns 0.250

# The ADI receive clock and PS FCLK0 are independent domains. Keep the vendor
# and XPM path-specific datapath-only CDC constraints active: a broad clock
# group would override them (Vivado TIMING-24). Do not add a blanket clock
# group here. Inspect all remaining custom FIFO CDC paths and constrain only
# the verified synchronizer/data crossings; this profile does not waive them.

set rx_data_ports [get_ports {rx_data_in_p[*]}]
# AD9361 register 0x006 controls RX data and RX_FRAME relative to DATA_CLK,
# about 0.3 ns per LSB per ADI AN-1441. The FRS overlay explicitly sets clock=0,
# data=4 and SKIP_ALL, so the driver restores that fixed phase rather than
# selecting one of its PRBS-tuned diagonal values. Keep a +/-1-LSB sensitivity
# interval around data-minus-clock=4 until the actual phase transfer is measured.
set ad936x_delay_lsb_ns 0.300
set fpga_idelay_tap_ns 0.078
set rx_fpga_init_taps 23
set rx_profile_delta_min_lsb 3
set rx_profile_delta_max_lsb 5
set rx_chip_phase_min_ns [expr {$rx_profile_delta_min_lsb * $ad936x_delay_lsb_ns}]
set rx_chip_phase_max_ns [expr {$rx_profile_delta_max_lsb * $ad936x_delay_lsb_ns}]
set rx_fpga_init_ns [expr {$rx_fpga_init_taps * $fpga_idelay_tap_ns}]
# AD9363 Rev.D Table 12, LVDS tDDRX: min 0 ns, max 1.5 ns.
set rx_data_max_ns [expr {1.500 + $rx_chip_phase_max_ns + $rx_fpga_init_ns + $assumed_board_skew_ns}]
set rx_data_min_ns [expr {0.000 + $rx_chip_phase_min_ns + $rx_fpga_init_ns - $assumed_board_skew_ns}]
set rx_frame_ports [get_ports {rx_frame_in_p}]
# AD9363 Rev.D Table 12, LVDS tDDDV: min 0 ns, max 1.0 ns.
set rx_frame_max_ns [expr {1.000 + $rx_chip_phase_max_ns + $rx_fpga_init_ns + $assumed_board_skew_ns}]
set rx_frame_min_ns [expr {0.000 + $rx_chip_phase_min_ns + $rx_fpga_init_ns - $assumed_board_skew_ns}]

# DATA_CLK is source-synchronous and the AD9363 interface is DDR. Constrain
# data launched from both clock edges. RX_FRAME gets its tighter datasheet tCO.
set_input_delay -clock rx_clk -max $rx_data_max_ns $rx_data_ports
set_input_delay -clock rx_clk -min $rx_data_min_ns $rx_data_ports
set_input_delay -clock rx_clk -clock_fall -add_delay -max $rx_data_max_ns $rx_data_ports
set_input_delay -clock rx_clk -clock_fall -add_delay -min $rx_data_min_ns $rx_data_ports

# Override the data-bus delay on RX_FRAME with its specified LVDS tDDDV range.
set_input_delay -clock rx_clk -max $rx_frame_max_ns $rx_frame_ports
set_input_delay -clock rx_clk -min $rx_frame_min_ns $rx_frame_ports
set_input_delay -clock rx_clk -clock_fall -add_delay -max $rx_frame_max_ns $rx_frame_ports
set_input_delay -clock rx_clk -clock_fall -add_delay -min $rx_frame_min_ns $rx_frame_ports

# The vendor core returns FB_CLK from the RX clock domain. With the project's
# DAC_CLK_EDGE_SEL=0, its ODDR mapping emits the inverted RX clock at FB_CLK.
# Model that source-synchronous relationship at the package output for TX
# timing checks. This is based on the current IP parameter; runtime changes
# to the edge selection would require updating this generated-clock model.
create_generated_clock -name tx_fb_clk -source [get_ports rx_clk_in_p] \
  -divide_by 1 -invert [get_ports tx_clk_out_p]

set tx_data_ports [get_ports {tx_data_out_p[*] tx_data_out_n[*]}]
set tx_frame_ports [get_ports {tx_frame_out_p tx_frame_out_n}]
# AD9363 Rev.D Table 12 gives tSTX=1 ns / tHTX=0 ns for TX_FRAME and TX_Dx.
# ADI AN-1441 Table 1 explicitly places those electrical setup/hold limits at
# the falling FB_CLK edge, so retain the falling-edge checks below. The AD9363
# digital-interface description also says TX data bursts are captured on both
# FB_CLK edges in DDR and burst-control signals are captured on the rising
# edge. Therefore add rising-edge checks as well. Applying the same datasheet
# tSTX/tHTX numbers to this rising edge is a provisional interpretation (AN-1441
# only explicitly calls out falling); validate against the complete interface
# timing diagram or ADI clarification before signoff. TX_FRAME is kept separate
# from payload because it is the burst marker, but its datasheet table lists the
# same tSTX/tHTX values. Do not apply these payload/frame limits to ENABLE or
# TXNRX; their timing depends on ENSM mode and is not specified by tSTX/tHTX.
# TX_DATA_DELAY=9 exceeds FB_CLK_DELAY=7 by 2 LSBs, so data is delayed relative
# to the capture clock by approximately +0.6 ns. The FRS overlay uses skip-TX
# tuning and the base DT's register settings, so this phase is fixed by the
# staged profile unless Linux changes the IIO delay controls. In the
# output-delay equations,
# the minimum uses data-min minus clock-max (opposite board-skew sign to the
# maximum), while this chip phase is positive for both. Revisit if Linux changes
# these registers or board skew is measured.
set tx_phase_ns [expr {(9 - 7) * $ad936x_delay_lsb_ns}]
set tx_out_max_ns [expr {1.000 + $assumed_board_skew_ns + $tx_phase_ns}]
set tx_out_min_ns [expr {0.000 - $assumed_board_skew_ns + $tx_phase_ns}]

# TX_D[5:0] payload is DDR: falling edge is the AN-1441 reference; rising edge
# is also captured per the AD9363 DDR interface description. -add_delay is
# required on the second edge so Vivado retains both edge relationships.
set_output_delay -clock tx_fb_clk -clock_fall -max $tx_out_max_ns $tx_data_ports
set_output_delay -clock tx_fb_clk -clock_fall -min $tx_out_min_ns $tx_data_ports
set_output_delay -clock tx_fb_clk -add_delay -max $tx_out_max_ns $tx_data_ports
set_output_delay -clock tx_fb_clk -add_delay -min $tx_out_min_ns $tx_data_ports

# TX_FRAME is the burst marker: its rising transition starts a burst, while
# AN-1441's electrical setup/hold table explicitly references FB_CLK falling.
# Keep the fall-edge limits and provisionally apply the same specified 1/0 ns
# limits to the rising capture edge; do not infer or waive unrelated ENSM pins.
set_output_delay -clock tx_fb_clk -clock_fall -max $tx_out_max_ns $tx_frame_ports
set_output_delay -clock tx_fb_clk -clock_fall -min $tx_out_min_ns $tx_frame_ports
set_output_delay -clock tx_fb_clk -add_delay -max $tx_out_max_ns $tx_frame_ports
set_output_delay -clock tx_fb_clk -add_delay -min $tx_out_min_ns $tx_frame_ports
