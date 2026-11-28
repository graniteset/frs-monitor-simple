// Small Gray-pointer asynchronous FIFO. The AD9361 user clock and the PS
// FCLK0 DSP clock are unrelated; this is the IQ clock-domain crossing.
module frs_async_fifo #(
    parameter integer WIDTH = 24,
    parameter integer ADDR_WIDTH = 6,
    // Use AMD/Xilinx's recognized asynchronous BRAM FIFO for the hardware
    // build. Keep the portable implementation as the default so open-source
    // simulators can test the exact same show-ahead FIFO contract.
    parameter integer USE_XPM_FIFO = 0
) (
    input  wire             wr_clk,
    input  wire             wr_resetn,
    input  wire             wr_en,
    input  wire [WIDTH-1:0] din,
    output wire             full,
    output reg              wr_overflow,
    input  wire             rd_clk,
    input  wire             rd_resetn,
    input  wire             rd_en,
    output wire [WIDTH-1:0] dout,
    output wire             empty
);
    localparam integer PTR_WIDTH = ADDR_WIDTH + 1;

    generate if (USE_XPM_FIFO != 0) begin : g_xpm_fifo
        // XPM_FIFO_ASYNC requires rst to be synchronous to wr_clk. The board
        // design uses a coordinated system reset for both domains; rd_resetn
        // independently gates the read interface until its local reset is
        // released. Register the common reset request in the write domain so
        // neither assertion nor release can change XPM rst between wr_clk
        // edges. Do not add independently asserted read-side resets without
        // revisiting this coordinated-reset contract.
        (* ASYNC_REG = "TRUE" *) reg fifo_reset_sync1 = 1'b1;
        (* ASYNC_REG = "TRUE" *) reg fifo_reset_sync2 = 1'b1;
        always @(posedge wr_clk) begin
            fifo_reset_sync1 <= !wr_resetn;
            fifo_reset_sync2 <= fifo_reset_sync1;
        end
        wire fifo_reset = fifo_reset_sync2;
        wire xpm_full;
        wire xpm_empty;
        wire xpm_wr_busy;
        wire xpm_rd_busy;
        wire [WIDTH-1:0] xpm_dout;

        // Do not use the coordinated XPM reset in either domain's data/flag
        // logic: wr_resetn and rd_resetn are released by different clock
        // edges and are asynchronous to the opposite domain. XPM's
        // busy/full/empty outputs and each local reset provide readiness.
        xpm_fifo_async #(
            .FIFO_MEMORY_TYPE("block"),
            .RELATED_CLOCKS(0),
            .FIFO_WRITE_DEPTH(1 << ADDR_WIDTH),
            .WRITE_DATA_WIDTH(WIDTH),
            .READ_DATA_WIDTH(WIDTH),
            .READ_MODE("fwft"),
            .FIFO_READ_LATENCY(0),
            .CDC_SYNC_STAGES(2),
            .USE_ADV_FEATURES("0000"),
            .SIM_ASSERT_CHK(0)
        ) fifo (
            .sleep(1'b0),
            .rst(fifo_reset),
            .wr_clk(wr_clk),
            .wr_en(wr_en && !xpm_full && !xpm_wr_busy && wr_resetn),
            .din(din),
            .full(xpm_full),
            .prog_full(),
            .wr_data_count(),
            .overflow(),
            .wr_rst_busy(xpm_wr_busy),
            .almost_full(),
            .wr_ack(),
            .rd_clk(rd_clk),
            .rd_en(rd_en && !xpm_empty && !xpm_rd_busy && rd_resetn),
            .dout(xpm_dout),
            .empty(xpm_empty),
            .prog_empty(),
            .rd_data_count(),
            .underflow(),
            .rd_rst_busy(xpm_rd_busy),
            .almost_empty(),
            .data_valid(),
            .injectsbiterr(1'b0),
            .injectdbiterr(1'b0),
            .sbiterr(),
            .dbiterr()
        );

        assign full = xpm_full || xpm_wr_busy || !wr_resetn;
        assign empty = xpm_empty || xpm_rd_busy || !rd_resetn;
        // In FWFT mode dout is the current head while empty is low, matching
        // the legacy distributed FIFO's combinational show-ahead interface.
        assign dout = xpm_dout;

        always @(posedge wr_clk or negedge wr_resetn) begin
            if (!wr_resetn)
                wr_overflow <= 1'b0;
            else if (wr_en && full && !xpm_wr_busy)
                wr_overflow <= 1'b1;
        end
    end else begin : g_portable_fifo
    reg [WIDTH-1:0] memory [0:(1 << ADDR_WIDTH)-1];
    reg [PTR_WIDTH-1:0] wr_bin;
    reg [PTR_WIDTH-1:0] wr_gray;
    reg [PTR_WIDTH-1:0] rd_bin;
    reg [PTR_WIDTH-1:0] rd_gray;
    (* ASYNC_REG = "TRUE" *) reg [PTR_WIDTH-1:0] rd_gray_wr_sync1;
    (* ASYNC_REG = "TRUE" *) reg [PTR_WIDTH-1:0] rd_gray_wr_sync2;
    (* ASYNC_REG = "TRUE" *) reg [PTR_WIDTH-1:0] wr_gray_rd_sync1;
    (* ASYNC_REG = "TRUE" *) reg [PTR_WIDTH-1:0] wr_gray_rd_sync2;

    wire wr_take = wr_en && !full;
    wire rd_take = rd_en && !empty;
    wire [PTR_WIDTH-1:0] wr_bin_next = wr_bin + wr_take;
    wire [PTR_WIDTH-1:0] wr_gray_next = (wr_bin_next >> 1) ^ wr_bin_next;
    wire [PTR_WIDTH-1:0] rd_bin_next = rd_bin + rd_take;
    wire [PTR_WIDTH-1:0] rd_gray_next = (rd_bin_next >> 1) ^ rd_bin_next;
    wire [PTR_WIDTH-1:0] full_compare = {
        ~rd_gray_wr_sync2[PTR_WIDTH-1:PTR_WIDTH-2],
        rd_gray_wr_sync2[PTR_WIDTH-3:0]
    };

    assign full = (wr_gray == full_compare);
    assign empty = (rd_gray == wr_gray_rd_sync2);
    assign dout = memory[rd_bin[ADDR_WIDTH-1:0]];

    always @(posedge wr_clk or negedge wr_resetn) begin
        if (!wr_resetn) begin
            wr_bin <= {PTR_WIDTH{1'b0}};
            wr_gray <= {PTR_WIDTH{1'b0}};
            rd_gray_wr_sync1 <= {PTR_WIDTH{1'b0}};
            rd_gray_wr_sync2 <= {PTR_WIDTH{1'b0}};
            wr_overflow <= 1'b0;
        end else begin
            rd_gray_wr_sync1 <= rd_gray;
            rd_gray_wr_sync2 <= rd_gray_wr_sync1;
            if (wr_en && full)
                wr_overflow <= 1'b1;
            if (wr_take) begin
                memory[wr_bin[ADDR_WIDTH-1:0]] <= din;
                wr_bin <= wr_bin_next;
                wr_gray <= wr_gray_next;
            end
        end
    end

    always @(posedge rd_clk or negedge rd_resetn) begin
        if (!rd_resetn) begin
            rd_bin <= {PTR_WIDTH{1'b0}};
            rd_gray <= {PTR_WIDTH{1'b0}};
            wr_gray_rd_sync1 <= {PTR_WIDTH{1'b0}};
            wr_gray_rd_sync2 <= {PTR_WIDTH{1'b0}};
        end else begin
            wr_gray_rd_sync1 <= wr_gray;
            wr_gray_rd_sync2 <= wr_gray_rd_sync1;
            if (rd_take) begin
                rd_bin <= rd_bin_next;
                rd_gray <= rd_gray_next;
            end
        end
    end
    end endgenerate
endmodule
