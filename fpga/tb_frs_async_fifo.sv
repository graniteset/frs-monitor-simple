`timescale 1ns/1ps
module tb_frs_async_fifo #(
    parameter integer FIFO_USE_XPM = 0
);
    // XPM block FIFOs require a minimum depth of 16; this still exercises 256
    // pointer wraps across the randomized 4096-word run.
    localparam integer ADDR_WIDTH = 4;
    localparam integer FIFO_DEPTH = 1 << ADDR_WIDTH;
    localparam integer RANDOM_WORDS = 4096;
    localparam integer RECOVERY_WORDS = 96;
    localparam integer SCOREBOARD_CAPACITY = 8192;

    reg wr_clk = 1'b0;
    reg rd_clk = 1'b0;
    reg global_resetn = 1'b0;
    reg [1:0] wr_reset_sync = 2'b00;
    reg [1:0] rd_reset_sync = 2'b00;
    wire wr_resetn = wr_reset_sync[1];
    wire rd_resetn = rd_reset_sync[1];

    // 14 ns and 10 ns clocks with offset phases. The first wr_clk rising edge
    // is at 7 ns and the first rd_clk rising edge is at 6 ns. Their rising
    // edges cannot coincide (1 = 10*n - 14*m has no integer solutions).
    always #7 wr_clk = ~wr_clk;
    initial begin
        #1;
        forever begin
            #5 rd_clk = ~rd_clk;
        end
    end

    // Runtime guard against accidentally introducing coincident active edges
    // if either clock's phase or period is changed in a later test edit.
    time last_positive_edge_time = 0;
    reg have_positive_edge_time = 1'b0;
    time wr_reset_release_time = 0;
    time rd_reset_release_time = 0;
    integer wr_rising_edges_checked = 0;
    integer rd_rising_edges_checked = 0;
    always @(posedge wr_resetn)
        if (wr_reset_release_time == 0)
            wr_reset_release_time = $time;
    always @(posedge rd_resetn)
        if (rd_reset_release_time == 0)
            rd_reset_release_time = $time;
    always @(posedge wr_clk) begin
        if (have_positive_edge_time && last_positive_edge_time == $time)
            $fatal(1, "wr_clk and rd_clk rising edges coincided at %0t", $time);
        last_positive_edge_time = $time;
        have_positive_edge_time = 1'b1;
        wr_rising_edges_checked = wr_rising_edges_checked + 1;
    end
    always @(posedge rd_clk) begin
        if (have_positive_edge_time && last_positive_edge_time == $time)
            $fatal(1, "rd_clk and wr_clk rising edges coincided at %0t", $time);
        last_positive_edge_time = $time;
        have_positive_edge_time = 1'b1;
        rd_rising_edges_checked = rd_rising_edges_checked + 1;
    end

    // Model the integration reset contract: common asynchronous assertion,
    // but independent two-clock synchronous release in each domain.
    always @(posedge wr_clk or negedge global_resetn) begin
        if (!global_resetn)
            wr_reset_sync <= 2'b00;
        else
            wr_reset_sync <= {wr_reset_sync[0], 1'b1};
    end
    always @(posedge rd_clk or negedge global_resetn) begin
        if (!global_resetn)
            rd_reset_sync <= 2'b00;
        else
            rd_reset_sync <= {rd_reset_sync[0], 1'b1};
    end

    reg wr_en = 1'b0;
    reg [15:0] din = 16'd0;
    wire full;
    wire wr_overflow;
    reg rd_en = 1'b0;
    wire [15:0] dout;
    wire empty;

    reg consumer_enable = 1'b0;
    reg [31:0] rd_rng = 32'h6d2b_79f5;
    reg [15:0] expected_data [0:SCOREBOARD_CAPACITY-1];
    integer write_count = 0;
    integer read_count = 0;
    integer accepted_after_reset = 0;

    frs_async_fifo #(
        .WIDTH(16), .ADDR_WIDTH(ADDR_WIDTH), .USE_XPM_FIFO(FIFO_USE_XPM)
    ) dut (
        .wr_clk(wr_clk), .wr_resetn(wr_resetn), .wr_en(wr_en), .din(din),
        .full(full), .wr_overflow(wr_overflow),
        .rd_clk(rd_clk), .rd_resetn(rd_resetn), .rd_en(rd_en),
        .dout(dout), .empty(empty)
    );

    function [31:0] lfsr_next(input [31:0] value);
        reg feedback;
        begin
            feedback = value[31] ^ value[21] ^ value[1] ^ value[0];
            lfsr_next = {value[30:0], feedback};
            if (lfsr_next == 32'd0)
                lfsr_next = 32'h1;
        end
    endfunction

    function [15:0] test_word(input integer sequence_number);
        reg [31:0] mixed;
        begin
            mixed = sequence_number * 32'h9e37_79b9;
            mixed = mixed ^ (mixed >> 13) ^ 32'ha5c3_17e9;
            test_word = mixed[15:0];
        end
    endfunction

    // Independent deterministic consumer stalls. A read is issued only when
    // data is present; explicit overflow/full tests below exercise the limits.
    always @(negedge rd_clk) begin
        if (!rd_resetn || !consumer_enable) begin
            rd_en = 1'b0;
        end else begin
            rd_rng = lfsr_next(rd_rng);
            rd_en = (rd_rng[1:0] != 2'b00) && !empty;
        end
    end

    always @(posedge wr_clk) begin
        if (wr_resetn && wr_en && !full) begin
            if (write_count >= SCOREBOARD_CAPACITY)
                $fatal(1, "write scoreboard overflow");
            expected_data[write_count] = din;
            write_count = write_count + 1;
            accepted_after_reset = accepted_after_reset + 1;
        end
    end

    always @(posedge rd_clk) begin
        if (rd_resetn && rd_en && !empty) begin
            if (read_count >= write_count)
                $fatal(1, "FIFO produced unwritten data at read index %0d", read_count);
            if (dout !== expected_data[read_count])
                $fatal(1, "FIFO order/data mismatch at read %0d: got 0x%04x expected 0x%04x",
                       read_count, dout, expected_data[read_count]);
            read_count = read_count + 1;
        end
    end

    task automatic send_word(input [15:0] value);
        begin
            @(negedge wr_clk);
            while (full)
                @(negedge wr_clk);
            din = value;
            wr_en = 1'b1;
            // The accepted write occurs on the intervening rising edge.
            @(negedge wr_clk);
            wr_en = 1'b0;
        end
    endtask

    task automatic wait_until_drained;
        begin
            wait (read_count == write_count);
            repeat (3) @(negedge rd_clk);
            if (!empty)
                $fatal(1, "FIFO did not report empty after scoreboard drained");
        end
    endtask

    integer i;
    integer stall_cycles;
    reg [31:0] wr_rng = 32'h1bad_f00d;
    integer before_overflow_writes;
    integer before_reset_writes;

    initial begin
        // Initial reset is released away from both active clock edges.
        #137;
        global_resetn = 1'b1;
        wait (wr_resetn && rd_resetn);
        #1ps;
        if (wr_reset_release_time == 0 || rd_reset_release_time == 0 ||
            wr_reset_release_time == rd_reset_release_time)
            $fatal(1, "test must exercise distinct write/read reset release edges");
        $display("PASS: independent reset releases observed at wr=%0t rd=%0t",
                 wr_reset_release_time, rd_reset_release_time);
        repeat (2) @(negedge wr_clk);

        if (!empty || full)
            $fatal(1, "FIFO reset state is not empty/not-full");

        // Verify the first word becomes visible with valid/non-empty semantics
        // and remains stable as show-ahead data while the consumer stalls.
        consumer_enable = 1'b0;
        send_word(test_word(0));
        wait (!empty);
        if (dout !== test_word(0))
            $fatal(1, "first word was not valid at the show-ahead output");
        repeat (3) begin
            @(posedge rd_clk);
            #1ps;
            if (empty || dout !== test_word(0))
                $fatal(1, "show-ahead head changed while consumer was stalled");
        end
        consumer_enable = 1'b1;
        wait_until_drained();
        if (write_count != 1 || read_count != 1)
            $fatal(1, "first-word latency/valid check did not consume one word");
        $display("PASS: first word is valid/show-ahead and stable through a read stall");

        // Exercise asynchronous ordering with deterministic independent stalls
        // and thousands of writes (hundreds of pointer wraps at depth eight).
        consumer_enable = 1'b1;
        for (i = 1; i <= RANDOM_WORDS; i = i + 1) begin
            wr_rng = lfsr_next(wr_rng);
            stall_cycles = {29'd0, wr_rng[2:0]};
            repeat (stall_cycles) @(negedge wr_clk);
            send_word(test_word(i));
        end
        wait_until_drained();
        if (write_count != RANDOM_WORDS + 1 || read_count != RANDOM_WORDS + 1)
            $fatal(1, "random traffic count mismatch: writes=%0d reads=%0d",
                   write_count, read_count);
        if (wr_overflow)
            $fatal(1, "unexpected overflow during backpressure-aware random traffic");
        $display("PASS: %0d randomized ordered words across unrelated clocks and repeated wraps",
                 RANDOM_WORDS);

        // Stop the reader, fill every entry, and prove an extra write is
        // rejected without corrupting or reordering the queued payload.
        @(negedge rd_clk);
        consumer_enable = 1'b0;
        rd_en = 1'b0;
        before_overflow_writes = write_count;
        for (i = 0; i < FIFO_DEPTH; i = i + 1)
            send_word(test_word(10000 + i));
        wait (full);
        if (write_count != before_overflow_writes + FIFO_DEPTH)
            $fatal(1, "FIFO did not accept exactly its depth before full");
        @(negedge wr_clk);
        din = 16'hdead;
        wr_en = 1'b1;
        @(negedge wr_clk);
        wr_en = 1'b0;
        if (!full || !wr_overflow)
            $fatal(1, "full write was not rejected and latched as overflow");
        if (write_count != before_overflow_writes + FIFO_DEPTH)
            $fatal(1, "overflow attempt was incorrectly counted as accepted");

        consumer_enable = 1'b1;
        wait_until_drained();
        if (!wr_overflow)
            $fatal(1, "overflow indication did not remain sticky until reset");
        $display("PASS: full FIFO rejects an extra write and preserves queued data");

        // Queue data, then perform the coordinated reset used by the bridge.
        // Reset intentionally flushes pending entries; post-reset traffic must
        // start cleanly and retain ordering.
        @(negedge rd_clk);
        consumer_enable = 1'b0;
        rd_en = 1'b0;
        for (i = 0; i < FIFO_DEPTH/2; i = i + 1)
            send_word(test_word(20000 + i));
        before_reset_writes = write_count;
        if (before_reset_writes - read_count != FIFO_DEPTH/2)
            $fatal(1, "expected queued data before coordinated reset");

        @(negedge wr_clk);
        #1ps;
        global_resetn = 1'b0;
        wr_en = 1'b0;
        rd_en = 1'b0;
        wait (!wr_resetn && !rd_resetn);
        #1ps;
        write_count = 0;
        read_count = 0;
        accepted_after_reset = 0;
        repeat (3) @(negedge wr_clk);
        #1ps;
        global_resetn = 1'b1;
        wait (wr_resetn && rd_resetn);
        repeat (2) @(negedge rd_clk);
        if (!empty || full || wr_overflow)
            $fatal(1, "coordinated reset failed to clear FIFO state/overflow");

        consumer_enable = 1'b1;
        for (i = 0; i < RECOVERY_WORDS; i = i + 1) begin
            wr_rng = lfsr_next(wr_rng);
            stall_cycles = {29'd0, wr_rng[2:0]};
            repeat (stall_cycles) @(negedge wr_clk);
            send_word(test_word(30000 + i));
        end
        wait_until_drained();
        if (write_count != RECOVERY_WORDS || read_count != RECOVERY_WORDS ||
            accepted_after_reset != RECOVERY_WORDS)
            $fatal(1, "post-reset recovery count mismatch: accepted=%0d writes=%0d reads=%0d",
                   accepted_after_reset, write_count, read_count);
        if (wr_overflow)
            $fatal(1, "unexpected overflow after coordinated reset recovery");

        $display("PASS: coordinated reset flushes pending data and recovers cleanly");
        $display("PASS: no coincident rising edges across %0d wr_clk and %0d rd_clk edges",
                 wr_rising_edges_checked, rd_rising_edges_checked);
        $display("PASS: asynchronous FIFO regression complete");
        $finish;
    end

    initial begin
        #2_000_000;
        $fatal(1, "asynchronous FIFO regression timed out");
    end
endmodule
