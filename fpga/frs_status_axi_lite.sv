// Read-only FRS sticky-status AXI4-Lite peripheral.
//
// Each event is first latched in the clock domain where it is generated. The
// resulting one-bit sticky state then crosses independently through a two-flop
// synchronizer into s_axi_aclk. The source flags remain asserted until their
// corresponding source reset, so this is safe for unrelated clock frequencies
// and does not rely on capturing a narrow pulse or coherently sampling a
// multi-bit counter.
//
// Register ABI (32-bit little-endian word, AXI-Lite address offset 0):
//   bit 0: ADC input/FIFO overrun or dropped sample
//   bit 1: AD9363 I/Q valid/enable pairing mismatch
//   bit 2: FRS audio DMAC FIFO rejected a write
//   bit 3: band 1 channelizer overrun
//   bit 4: band 2 channelizer overrun
//   bit 5: invalid channel indication
// Writes return SLVERR. Bits clear only on the matching source reset.
module frs_status_axi_lite (
    input  wire        adc_clk,
    input  wire        adc_resetn,
    input  wire [1:0]  adc_events,
    input  wire        dsp_clk,
    input  wire        dsp_resetn,
    input  wire [3:0]  dsp_events,

    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 s_axi_aclk CLK" *)
    (* X_INTERFACE_PARAMETER = "XIL_INTERFACENAME s_axi_aclk, ASSOCIATED_BUSIF S_AXI, ASSOCIATED_RESET s_axi_aresetn, FREQ_HZ 100000000" *)
    input  wire        s_axi_aclk,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 s_axi_aresetn RST" *)
    (* X_INTERFACE_PARAMETER = "XIL_INTERFACENAME s_axi_aresetn, POLARITY ACTIVE_LOW" *)
    input  wire        s_axi_aresetn,

    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI AWADDR" *)
    (* X_INTERFACE_PARAMETER = "XIL_INTERFACENAME S_AXI, PROTOCOL AXI4LITE, DATA_WIDTH 32, ADDR_WIDTH 12, FREQ_HZ 100000000, ID_WIDTH 0, AWUSER_WIDTH 0, ARUSER_WIDTH 0, WUSER_WIDTH 0, RUSER_WIDTH 0, BUSER_WIDTH 0" *)
    input wire [11:0] s_axi_awaddr,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI AWPROT" *) input wire [2:0] s_axi_awprot,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI AWVALID" *) input wire s_axi_awvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI AWREADY" *) output reg s_axi_awready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI WDATA" *) input wire [31:0] s_axi_wdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI WSTRB" *) input wire [3:0] s_axi_wstrb,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI WVALID" *) input wire s_axi_wvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI WREADY" *) output reg s_axi_wready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI BRESP" *) output reg [1:0] s_axi_bresp,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI BVALID" *) output reg s_axi_bvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI BREADY" *) input wire s_axi_bready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI ARADDR" *) input wire [11:0] s_axi_araddr,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI ARPROT" *) input wire [2:0] s_axi_arprot,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI ARVALID" *) input wire s_axi_arvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI ARREADY" *) output reg s_axi_arready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI RDATA" *) output reg [31:0] s_axi_rdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI RRESP" *) output reg [1:0] s_axi_rresp,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI RVALID" *) output reg s_axi_rvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 S_AXI RREADY" *) input wire s_axi_rready
);
    localparam [1:0] AXI_RESP_OKAY   = 2'b00;
    localparam [1:0] AXI_RESP_SLVERR = 2'b10;

    reg [1:0] adc_sticky;
    reg [3:0] dsp_sticky;
    (* ASYNC_REG = "TRUE" *) reg [5:0] status_sync1;
    (* ASYNC_REG = "TRUE" *) reg [5:0] status_sync2;
    wire [5:0] status_source = {dsp_sticky, adc_sticky};

    always @(posedge adc_clk or negedge adc_resetn) begin
        if (!adc_resetn)
            adc_sticky <= 2'b00;
        else
            adc_sticky <= adc_sticky | adc_events;
    end

    always @(posedge dsp_clk or negedge dsp_resetn) begin
        if (!dsp_resetn)
            dsp_sticky <= 4'b0000;
        else
            dsp_sticky <= dsp_sticky | dsp_events;
    end

    always @(posedge s_axi_aclk or negedge s_axi_aresetn) begin
        if (!s_axi_aresetn) begin
            status_sync1 <= 6'b0;
            status_sync2 <= 6'b0;
        end else begin
            status_sync1 <= status_source;
            status_sync2 <= status_sync1;
        end
    end

    // Write-only address/data acceptance is buffered independently as
    // required by AXI-Lite. Every completed write is rejected with SLVERR;
    // no path from WDATA/WSTRB can alter the sticky status.
    reg aw_seen;
    reg w_seen;
    reg [11:0] awaddr_saved;

    always @(posedge s_axi_aclk or negedge s_axi_aresetn) begin
        if (!s_axi_aresetn) begin
            s_axi_awready <= 1'b0;
            s_axi_wready <= 1'b0;
            s_axi_bvalid <= 1'b0;
            s_axi_bresp <= AXI_RESP_SLVERR;
            aw_seen <= 1'b0;
            w_seen <= 1'b0;
            awaddr_saved <= 12'b0;
        end else begin
            s_axi_awready <= 1'b0;
            s_axi_wready <= 1'b0;
            if (!aw_seen && !s_axi_awready && s_axi_awvalid) begin
                s_axi_awready <= 1'b1;
                awaddr_saved <= s_axi_awaddr;
            end
            if (!w_seen && !s_axi_wready && s_axi_wvalid)
                s_axi_wready <= 1'b1;
            if (s_axi_awready && s_axi_awvalid)
                aw_seen <= 1'b1;
            if (s_axi_wready && s_axi_wvalid)
                w_seen <= 1'b1;

            if (!s_axi_bvalid &&
                (aw_seen || (s_axi_awready && s_axi_awvalid)) &&
                (w_seen || (s_axi_wready && s_axi_wvalid))) begin
                s_axi_bvalid <= 1'b1;
                s_axi_bresp <= AXI_RESP_SLVERR;
                aw_seen <= 1'b0;
                w_seen <= 1'b0;
            end else if (s_axi_bvalid && s_axi_bready) begin
                s_axi_bvalid <= 1'b0;
            end
        end
    end

    // Read channel supports one outstanding transaction. Only aligned offset
    // zero is implemented; all other offsets return SLVERR and zero data.
    always @(posedge s_axi_aclk or negedge s_axi_aresetn) begin
        if (!s_axi_aresetn) begin
            s_axi_arready <= 1'b0;
            s_axi_rvalid <= 1'b0;
            s_axi_rdata <= 32'b0;
            s_axi_rresp <= AXI_RESP_OKAY;
        end else begin
            s_axi_arready <= 1'b0;
            if (!s_axi_arready && !s_axi_rvalid && s_axi_arvalid) begin
                s_axi_arready <= 1'b1;
                if (s_axi_araddr[11:2] == 10'b0 && s_axi_araddr[1:0] == 2'b0) begin
                    s_axi_rdata <= {26'b0, status_sync2};
                    s_axi_rresp <= AXI_RESP_OKAY;
                end else begin
                    s_axi_rdata <= 32'b0;
                    s_axi_rresp <= AXI_RESP_SLVERR;
                end
            end
            if (s_axi_arready && s_axi_arvalid)
                s_axi_rvalid <= 1'b1;
            else if (s_axi_rvalid && s_axi_rready)
                s_axi_rvalid <= 1'b0;
        end
    end

    /* verilator lint_off UNUSEDSIGNAL */
    wire unused_inputs = ^{s_axi_awprot, s_axi_wdata, s_axi_wstrb,
                           s_axi_arprot, awaddr_saved};
    /* verilator lint_on UNUSEDSIGNAL */
endmodule
