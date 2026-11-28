// Transparent, zero-latency buffer for the vendor raw-IQ FIFO DATA bus.
//
// The CLG400 implementation has a very short same-clock path from cpack's
// registered 64-bit word to the ADC-DMAC input BRAM.  Two preserved LUT1
// buffers add physical data-path delay without changing FIFO timing,
// backpressure, word contents, or the existing raw-IQ interface protocol.
// The control/handshake signals remain direct wires.
module frs_fifo_wr_hold_delay (
    (* X_INTERFACE_INFO = "analog.com:interface:fifo_wr_rtl:1.0 fifo_wr_in EN" *)
    input  wire        fifo_wr_in_en,
    (* X_INTERFACE_INFO = "analog.com:interface:fifo_wr_rtl:1.0 fifo_wr_in DATA" *)
    input  wire [63:0] fifo_wr_in_data,
    (* X_INTERFACE_INFO = "analog.com:interface:fifo_wr_rtl:1.0 fifo_wr_in OVERFLOW" *)
    output wire        fifo_wr_in_overflow,
    (* X_INTERFACE_INFO = "analog.com:interface:fifo_wr_rtl:1.0 fifo_wr_in SYNC" *)
    input  wire        fifo_wr_in_sync,
    (* X_INTERFACE_INFO = "analog.com:interface:fifo_wr_rtl:1.0 fifo_wr_in XFER_REQ" *)
    output wire        fifo_wr_in_xfer_req,

    (* X_INTERFACE_INFO = "analog.com:interface:fifo_wr_rtl:1.0 fifo_wr_out EN" *)
    output wire        fifo_wr_out_en,
    (* X_INTERFACE_INFO = "analog.com:interface:fifo_wr_rtl:1.0 fifo_wr_out DATA" *)
    output wire [63:0] fifo_wr_out_data,
    (* X_INTERFACE_INFO = "analog.com:interface:fifo_wr_rtl:1.0 fifo_wr_out OVERFLOW" *)
    input  wire        fifo_wr_out_overflow,
    (* X_INTERFACE_INFO = "analog.com:interface:fifo_wr_rtl:1.0 fifo_wr_out SYNC" *)
    output wire        fifo_wr_out_sync,
    (* X_INTERFACE_INFO = "analog.com:interface:fifo_wr_rtl:1.0 fifo_wr_out XFER_REQ" *)
    input  wire        fifo_wr_out_xfer_req
);
    assign fifo_wr_out_en = fifo_wr_in_en;
    assign fifo_wr_out_sync = fifo_wr_in_sync;
    assign fifo_wr_in_overflow = fifo_wr_out_overflow;
    assign fifo_wr_in_xfer_req = fifo_wr_out_xfer_req;

`ifdef SYNTHESIS
    wire [63:0] data_mid;
    genvar bit_index;
    generate
        for (bit_index = 0; bit_index < 64; bit_index = bit_index + 1) begin : g_hold_delay
            (* DONT_TOUCH = "TRUE", KEEP = "TRUE" *)
            LUT1 #(.INIT(2'b10)) delay_lut0 (
                .I0(fifo_wr_in_data[bit_index]), .O(data_mid[bit_index])
            );
            (* DONT_TOUCH = "TRUE", KEEP = "TRUE" *)
            LUT1 #(.INIT(2'b10)) delay_lut1 (
                .I0(data_mid[bit_index]), .O(fifo_wr_out_data[bit_index])
            );
        end
    endgenerate
`else
    // Primitive simulation is not needed to verify this bit-preserving
    // combinational wrapper; Vivado synthesis uses the explicit LUT1 chain.
    assign fifo_wr_out_data = fifo_wr_in_data;
`endif
endmodule
