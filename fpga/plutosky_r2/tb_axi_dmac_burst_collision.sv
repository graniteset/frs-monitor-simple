`timescale 1ns/1ps

// Focused regression for the ADI AXI-DMAC store-and-forward BRAM's WRITE_FIRST
// collision advisory. Compile against the exact vendor axi_dmac_burst_memory,
// resize, sync_bits, and ad_mem_asym sources used by the Vivado project.
module tb_axi_dmac_burst_collision;
    localparam integer DATA_WIDTH = 64;
    localparam integer ID_WIDTH = 4;          // axi_dmac FIFO_SIZE=8 -> ID_WIDTH=4
    localparam integer MAX_BYTES_PER_BURST = 128;
    localparam integer BEATS_PER_BURST = MAX_BYTES_PER_BURST / (DATA_WIDTH / 8);
    localparam integer BURSTS = 24;
    localparam integer FIFO_SIZE_BURSTS = 8;

    reg clk = 1'b0;
    always #5 clk = ~clk;

    reg reset = 1'b1;
    reg src_valid = 1'b0;
    reg [DATA_WIDTH-1:0] src_data = '0;
    reg src_last = 1'b0;
    wire [ID_WIDTH-1:0] src_data_request_id;

    wire dest_valid;
    reg dest_ready = 1'b0;
    wire [DATA_WIDTH-1:0] dest_data;
    wire dest_last;
    wire [DATA_WIDTH/8-1:0] dest_strb;
    wire [6:0] dest_burst_info_length;
    wire dest_burst_info_partial;
    wire [ID_WIDTH-1:0] dest_burst_info_id;
    wire dest_burst_info_write;
    wire [ID_WIDTH-1:0] dest_request_id;
    reg [ID_WIDTH-1:0] dest_data_request_id = '0;
    wire [ID_WIDTH-1:0] dest_data_response_id;

    integer source_burst = 0;
    integer source_beat = 0;
    integer source_bursts_done = 0;
    integer accepted_dest_bursts = 0;
    integer read_bursts_done = 0;
    integer received_beats = 0;
    integer cycle_count = 0;
    integer concurrent_memory_accesses = 0;
    integer output_stall_cycles = 0;

    function automatic [DATA_WIDTH-1:0] sample_word(input integer burst, input integer beat);
        sample_word = {16'hf25a, burst[15:0], 16'h5ac2, beat[15:0]};
    endfunction

    function automatic [ID_WIDTH-1:0] gray_id(input integer binary_value);
        reg [ID_WIDTH-1:0] binary_bits;
        begin
            binary_bits = binary_value[ID_WIDTH-1:0];
            gray_id = binary_bits ^ (binary_bits >> 1);
        end
    endfunction

    axi_dmac_burst_memory #(
        .DATA_WIDTH_SRC(DATA_WIDTH),
        .DATA_WIDTH_DEST(DATA_WIDTH),
        .ID_WIDTH(ID_WIDTH),
        .MAX_BYTES_PER_BURST(MAX_BYTES_PER_BURST),
        .ASYNC_CLK(0),
        .BYTES_PER_BEAT_WIDTH_SRC(3),
        .BYTES_PER_BURST_WIDTH(7),
        .DMA_LENGTH_ALIGN(3),
        .ENABLE_DIAGNOSTICS_IF(0),
        .ALLOW_ASYM_MEM(0)
    ) dut (
        .src_clk(clk), .src_reset(reset),
        .src_data_valid(src_valid), .src_data(src_data),
        .src_data_last(src_last), .src_data_valid_bytes(3'b111),
        .src_data_partial_burst(1'b0), .src_data_request_id(src_data_request_id),
        .dest_clk(clk), .dest_reset(reset),
        .dest_data_valid(dest_valid), .dest_data_ready(dest_ready),
        .dest_data(dest_data), .dest_data_last(dest_last), .dest_data_strb(dest_strb),
        .dest_burst_info_length(dest_burst_info_length),
        .dest_burst_info_partial(dest_burst_info_partial),
        .dest_burst_info_id(dest_burst_info_id),
        .dest_burst_info_write(dest_burst_info_write),
        .dest_request_id(dest_request_id),
        .dest_data_request_id(dest_data_request_id),
        .dest_data_response_id(dest_data_response_id),
        .dest_diag_level_bursts()
    );

    // Drive source traffic while respecting the configured eight-burst store
    // capacity. Destination requests are issued only for completed source bursts.
    always @(negedge clk) begin
        if (reset) begin
            src_valid = 1'b0;
            src_last = 1'b0;
            dest_ready = 1'b0;
        end else begin
            dest_ready = (cycle_count % 5 != 0); // deterministic backpressure
            if (source_burst < BURSTS &&
                (source_burst - read_bursts_done) < FIFO_SIZE_BURSTS) begin
                src_valid = 1'b1;
                src_last = (source_beat == BEATS_PER_BURST - 1);
                src_data = sample_word(source_burst, source_beat);
            end else begin
                src_valid = 1'b0;
                src_last = 1'b0;
            end

            if (source_bursts_done > accepted_dest_bursts)
                dest_data_request_id = gray_id(accepted_dest_bursts + 1);
        end
    end

    always @(posedge clk) begin
        if (reset) begin
            cycle_count = 0;
        end else begin
            cycle_count = cycle_count + 1;

            // REQP-181 is about a same-address dual-port BRAM read/write. Check
            // the actual addresses/enables entering the vendor memory, not a
            // higher-level approximation.
            if ((dut.src_beat !== 1'b0 && dut.src_beat !== 1'b1) ||
                (dut.dest_beat !== 1'b0 && dut.dest_beat !== 1'b1))
                $fatal(1, "unknown BRAM enable at cycle %0d: src=%b dest=%b",
                       cycle_count, dut.src_beat, dut.dest_beat);
            if (dut.src_beat && dut.dest_beat) begin
                if ((^dut.src_waddr) === 1'bx || (^dut.dest_raddr) === 1'bx)
                    $fatal(1, "unknown BRAM address during concurrent access at cycle %0d",
                           cycle_count);
                if (dut.src_waddr == dut.dest_raddr)
                    $fatal(1, "WRITE_FIRST collision: src write and dest read addr=%0h at cycle %0d",
                           dut.src_waddr, cycle_count);
                concurrent_memory_accesses = concurrent_memory_accesses + 1;
            end

            if (dest_valid && !dest_ready)
                output_stall_cycles = output_stall_cycles + 1;

            if (src_valid) begin
                if (source_beat == BEATS_PER_BURST - 1) begin
                    source_beat = 0;
                    source_burst = source_burst + 1;
                    source_bursts_done = source_bursts_done + 1;
                end else begin
                    source_beat = source_beat + 1;
                end
            end

            if (dut.dest_burst_valid && dut.dest_burst_ready)
                accepted_dest_bursts = accepted_dest_bursts + 1;

            if (dest_valid && dest_ready) begin
                if (received_beats >= BURSTS * BEATS_PER_BURST)
                    $fatal(1, "received more data than expected");
                if (dest_data !== sample_word(received_beats / BEATS_PER_BURST,
                                              received_beats % BEATS_PER_BURST))
                    $fatal(1, "data mismatch at output beat %0d: got %h expected %h",
                           received_beats, dest_data,
                           sample_word(received_beats / BEATS_PER_BURST,
                                       received_beats % BEATS_PER_BURST));
                if (dest_last !== (received_beats % BEATS_PER_BURST == BEATS_PER_BURST - 1))
                    $fatal(1, "last mismatch at output beat %0d: got %b expected %b burst_len=%h beat=%h",
                           received_beats, dest_last,
                           (received_beats % BEATS_PER_BURST == BEATS_PER_BURST - 1),
                           dest_burst_info_length, dut.dest_beat_counter);
                received_beats = received_beats + 1;
                if (dest_last)
                    read_bursts_done = read_bursts_done + 1;
                if (received_beats == BURSTS * BEATS_PER_BURST) begin
                    if (concurrent_memory_accesses == 0)
                        $fatal(1, "test did not exercise simultaneous BRAM read/write traffic");
                    $display("PASS: %0d 128-byte bursts (%0d beats), %0d output-stall cycles, %0d simultaneous distinct-address BRAM accesses; no same-address read/write collision",
                             BURSTS, received_beats, output_stall_cycles,
                             concurrent_memory_accesses);
                    $finish;
                end
            end

            if (cycle_count > 20000)
                $fatal(1, "timeout: sent=%0d complete=%0d accepted=%0d read=%0d beats=%0d",
                       source_burst, source_bursts_done, accepted_dest_bursts,
                       read_bursts_done, received_beats);
        end
    end

    initial begin
        // Exercise the combinational path through src_id_next before traffic.
        // The DUT registers have declaration initializers, but an all-zero
        // declaration-initialized input vector need not create an event in all
        // event-driven simulators before the first real sample.
        #1 src_valid = 1'b1;
        src_last = 1'b1;
        #2 src_valid = 1'b0;
        src_last = 1'b0;
        repeat (4) @(posedge clk);
        @(negedge clk) reset = 1'b0;
    end
endmodule
