`timescale 1ns/1ps

// Minimal simulation model for the XPM interface. This test targets the
// wrapper's reset source and edge contract, not XPM FIFO data-path behavior.
module xpm_fifo_async #(
    parameter FIFO_MEMORY_TYPE = "block",
    parameter integer RELATED_CLOCKS = 0,
    parameter integer FIFO_WRITE_DEPTH = 16,
    parameter integer WRITE_DATA_WIDTH = 16,
    parameter integer READ_DATA_WIDTH = WRITE_DATA_WIDTH,
    parameter READ_MODE = "fwft",
    parameter integer FIFO_READ_LATENCY = 0,
    parameter integer CDC_SYNC_STAGES = 2,
    parameter USE_ADV_FEATURES = "0000",
    parameter integer SIM_ASSERT_CHK = 0
) (
    input wire sleep,
    input wire rst,
    input wire wr_clk,
    input wire wr_en,
    input wire [WRITE_DATA_WIDTH-1:0] din,
    output wire full,
    output wire prog_full,
    output wire [3:0] wr_data_count,
    output wire overflow,
    output wire wr_rst_busy,
    output wire almost_full,
    output wire wr_ack,
    input wire rd_clk,
    input wire rd_en,
    output wire [READ_DATA_WIDTH-1:0] dout,
    output wire empty,
    output wire prog_empty,
    output wire [3:0] rd_data_count,
    output wire underflow,
    output wire rd_rst_busy,
    output wire almost_empty,
    output wire data_valid,
    input wire injectsbiterr,
    input wire injectdbiterr,
    output wire sbiterr,
    output wire dbiterr
);
    reg wr_busy = 1'b1;
    reg rd_busy = 1'b1;
    always @(posedge wr_clk)
        wr_busy <= rst;
    always @(posedge rd_clk)
        rd_busy <= rst;
    assign full = 1'b0;
    assign prog_full = 1'b0;
    assign wr_data_count = 4'b0;
    assign overflow = 1'b0;
    assign wr_rst_busy = wr_busy;
    assign almost_full = 1'b0;
    assign wr_ack = 1'b0;
    assign dout = {READ_DATA_WIDTH{1'b0}};
    assign empty = 1'b1;
    assign prog_empty = 1'b1;
    assign rd_data_count = 4'b0;
    assign underflow = 1'b0;
    assign rd_rst_busy = rd_busy;
    assign almost_empty = 1'b1;
    assign data_valid = 1'b0;
    assign sbiterr = 1'b0;
    assign dbiterr = 1'b0;
endmodule

module tb_frs_async_fifo_xpm_reset;
    reg wr_clk = 1'b0;
    reg rd_clk = 1'b0;
    reg wr_resetn = 1'b0;
    reg rd_resetn = 1'b0;
    reg wr_en = 1'b0;
    reg rd_en = 1'b0;
    reg [7:0] din = 8'h00;
    wire full;
    wire wr_overflow;
    wire [7:0] dout;
    wire empty;
    wire xpm_rst = dut.g_xpm_fifo.fifo_reset;
    time last_wr_edge = 0;
    time last_reset_transition = 0;
    integer reset_transition_count = 0;
    reg saw_wr_edge = 1'b0;

    always #5 wr_clk = ~wr_clk;
    initial begin
        #2;
        forever #7 rd_clk = ~rd_clk;
    end

    always @(posedge wr_clk) begin
        last_wr_edge = $time;
        saw_wr_edge = 1'b1;
    end

    always @(xpm_rst) begin
        // Ignore the initial declaration-time value; every functional change
        // after the clocks start must coincide with a write-clock edge.
        if (saw_wr_edge) begin
            if ($time != last_wr_edge)
                $fatal(1, "XPM rst transitioned off wr_clk edge at %0t (last edge %0t)",
                       $time, last_wr_edge);
            reset_transition_count = reset_transition_count + 1;
            last_reset_transition = $time;
        end
    end

    frs_async_fifo #(
        .WIDTH(8), .ADDR_WIDTH(4), .USE_XPM_FIFO(1)
    ) dut (
        .wr_clk(wr_clk), .wr_resetn(wr_resetn), .wr_en(wr_en), .din(din),
        .full(full), .wr_overflow(wr_overflow),
        .rd_clk(rd_clk), .rd_resetn(rd_resetn), .rd_en(rd_en),
        .dout(dout), .empty(empty)
    );

    initial begin
        #1ps;
        if (xpm_rst !== 1'b1)
            $fatal(1, "XPM rst must power up asserted from its safe initialized pipeline");
    end

    initial begin
        #13 wr_resetn = 1'b1;  // Between write-clock edges.
        #4 rd_resetn = 1'b1;   // Releases later, on a different clock phase.
        wait (xpm_rst == 1'b0);
        #1ps;
        if (last_reset_transition != last_wr_edge)
            $fatal(1, "XPM rst release was not recorded on a write-clock edge");
        wait (!dut.g_xpm_fifo.xpm_wr_busy && !dut.g_xpm_fifo.xpm_rd_busy);
        #1ps;
        if (!empty || full)
            $fatal(1, "domain-local XPM flags were not in their empty/not-full state");
        $display("PASS: XPM reset release is wr_clk synchronous after staggered local reset release");

        // Assert the coordinated system reset away from wr_clk; XPM rst must
        // remain unchanged until a write-clock edge, then assert synchronously.
        #14;
        wr_resetn = 1'b0;
        rd_resetn = 1'b0;
        #1ps;
        if (xpm_rst !== 1'b0)
            $fatal(1, "XPM rst changed immediately on asynchronous system-reset assertion");
        wait (xpm_rst == 1'b1);
        #1ps;
        if (reset_transition_count != 2)
            $fatal(1, "expected exactly two XPM reset transitions, observed %0d",
                   reset_transition_count);
        if (last_reset_transition != last_wr_edge)
            $fatal(1, "XPM rst assertion was not recorded on a write-clock edge");
        $display("PASS: XPM reset assertion and release both occur only on wr_clk edges");
        $finish;
    end

    initial begin
        #500;
        $fatal(1, "XPM reset edge regression timed out");
    end
endmodule
