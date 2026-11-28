# Early primary-clock declaration for the CLG400 AD9363 profile.
#
# This clock-only XDC must be processed before ADI's generated util-clock XDCs,
# which refer to rx_clk while declaring clocks derived from the radio interface.
# Keep this file deliberately limited to the source clock; profile I/O delays
# and the PS/RX asynchronous clock grouping belong in the late XDC.
#
# The disposable-project preparation helper removes only the exact inherited
# 4.000 ns rx_clk line from the copied CLG400 system_constr.xdc before this is
# added. This is a profile clock, not an additional clock on the same port.
create_clock -name rx_clk -period 39.063 [get_ports rx_clk_in_p]
