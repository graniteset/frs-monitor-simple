`timescale 1ns/1ps
module tb_frs_fifo_wr_hold_delay;
    reg en = 1'b0;
    reg [63:0] data = 64'b0;
    reg sync = 1'b0;
    reg overflow = 1'b0;
    reg xfer_req = 1'b0;
    wire in_overflow;
    wire in_xfer_req;
    wire out_en;
    wire [63:0] out_data;
    wire out_sync;

    frs_fifo_wr_hold_delay dut (
        .fifo_wr_in_en(en), .fifo_wr_in_data(data),
        .fifo_wr_in_overflow(in_overflow), .fifo_wr_in_sync(sync),
        .fifo_wr_in_xfer_req(in_xfer_req),
        .fifo_wr_out_en(out_en), .fifo_wr_out_data(out_data),
        .fifo_wr_out_overflow(overflow), .fifo_wr_out_sync(out_sync),
        .fifo_wr_out_xfer_req(xfer_req)
    );

    integer i;
    initial begin
        for (i = 0; i < 256; i = i + 1) begin
            en = i[0];
            data = 64'hd3a5_5a3c_0123_4567 ^ (64'h0101_0101_0101_0101 * i);
            sync = i[1];
            overflow = i[2];
            xfer_req = i[3];
            #1;
            if (out_en !== en || out_data !== data || out_sync !== sync ||
                in_overflow !== overflow || in_xfer_req !== xfer_req)
                $fatal(1, "FIFO pass-through mismatch at pattern %0d", i);
        end
        $display("FRS FIFO hold-delay pass-through test passed");
        $finish;
    end
endmodule
