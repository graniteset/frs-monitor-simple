`timescale 1ns/1ps
module tb_frs_status_axi_lite;
    reg adc_clk = 1'b0;
    reg dsp_clk = 1'b0;
    reg s_axi_aclk = 1'b0;
    always #7 adc_clk = ~adc_clk;
    always #5 dsp_clk = ~dsp_clk;
    always #5 s_axi_aclk = ~s_axi_aclk;

    reg adc_resetn = 1'b0;
    reg dsp_resetn = 1'b0;
    reg s_axi_aresetn = 1'b0;
    reg [1:0] adc_events = 2'b0;
    reg [3:0] dsp_events = 4'b0;

    reg [11:0] s_axi_awaddr = 12'b0;
    reg [2:0] s_axi_awprot = 3'b0;
    reg s_axi_awvalid = 1'b0;
    wire s_axi_awready;
    reg [31:0] s_axi_wdata = 32'b0;
    reg [3:0] s_axi_wstrb = 4'b0;
    reg s_axi_wvalid = 1'b0;
    wire s_axi_wready;
    wire [1:0] s_axi_bresp;
    wire s_axi_bvalid;
    reg s_axi_bready = 1'b0;
    reg [11:0] s_axi_araddr = 12'b0;
    reg [2:0] s_axi_arprot = 3'b0;
    reg s_axi_arvalid = 1'b0;
    wire s_axi_arready;
    wire [31:0] s_axi_rdata;
    wire [1:0] s_axi_rresp;
    wire s_axi_rvalid;
    reg s_axi_rready = 1'b0;

    frs_status_axi_lite dut (.*);

    task automatic read_word(input [11:0] address,
                             output [31:0] data,
                             output [1:0] response);
        begin
            @(negedge s_axi_aclk);
            s_axi_araddr = address;
            s_axi_arvalid = 1'b1;
            do @(posedge s_axi_aclk); while (!s_axi_arready);
            @(negedge s_axi_aclk);
            s_axi_arvalid = 1'b0;
            s_axi_rready = 1'b1;
            do @(posedge s_axi_aclk); while (!s_axi_rvalid);
            data = s_axi_rdata;
            response = s_axi_rresp;
            @(negedge s_axi_aclk);
            s_axi_rready = 1'b0;
        end
    endtask

    task automatic expect_status(input [5:0] expected, input [255:0] label_text);
        reg [31:0] data;
        reg [1:0] response;
        begin
            read_word(12'h000, data, response);
            if (response !== 2'b00 || data !== {26'b0, expected})
                $fatal(1, "%0s: status=%h response=%b expected=%h",
                       label_text, data, response, expected);
        end
    endtask

    initial begin
        repeat (4) @(negedge s_axi_aclk);
        adc_resetn = 1'b1;
        dsp_resetn = 1'b1;
        s_axi_aresetn = 1'b1;
        repeat (5) @(negedge s_axi_aclk);
        expect_status(6'b0, "reset status");

        // ADC-domain one-cycle events must latch and cross independently.
        @(negedge adc_clk);
        adc_events = 2'b01;
        @(negedge adc_clk);
        adc_events = 2'b00;
        // DSP-domain events map bits 2..5 in the ABI.
        @(negedge dsp_clk);
        dsp_events = 4'b1010;
        @(negedge dsp_clk);
        dsp_events = 4'b0000;
        repeat (6) @(negedge s_axi_aclk);
        expect_status(6'b101001, "latched source events");
        repeat (10) @(negedge s_axi_aclk);
        expect_status(6'b101001, "sticky hold after event removal");

        // An unimplemented address must fail closed without altering status.
        begin : test_bad_read
            reg [31:0] data;
            reg [1:0] response;
            read_word(12'h004, data, response);
            if (response !== 2'b10 || data !== 32'b0)
                $fatal(1, "bad address did not return SLVERR/zero");
        end

        // Writes are rejected even if both independent AXI channels arrive.
        @(negedge s_axi_aclk);
        s_axi_awaddr = 12'h000;
        s_axi_awvalid = 1'b1;
        s_axi_wdata = 32'hffff_ffff;
        s_axi_wstrb = 4'hf;
        s_axi_wvalid = 1'b1;
        s_axi_bready = 1'b1;
        wait (s_axi_awready && s_axi_wready);
        @(posedge s_axi_aclk);
        @(negedge s_axi_aclk);
        s_axi_awvalid = 1'b0;
        s_axi_wvalid = 1'b0;
        wait (s_axi_bvalid);
        if (s_axi_bresp !== 2'b10)
            $fatal(1, "write to read-only status register did not return SLVERR");
        @(negedge s_axi_aclk);
        s_axi_bready = 1'b0;
        expect_status(6'b101001, "write rejection preserves status");

        // Source reset clears its local sticky bits; bus reset clears the
        // synchronizer and the register view as well.
        @(negedge s_axi_aclk);
        adc_resetn = 1'b0;
        dsp_resetn = 1'b0;
        s_axi_aresetn = 1'b0;
        repeat (3) @(negedge s_axi_aclk);
        adc_resetn = 1'b1;
        dsp_resetn = 1'b1;
        s_axi_aresetn = 1'b1;
        repeat (5) @(negedge s_axi_aclk);
        expect_status(6'b0, "reset clears sticky status");

        $display("PASS: FRS status events latch per source clock, cross safely, read-only ABI holds and resets");
        $finish;
    end

    initial begin
        #20000;
        $fatal(1, "FRS status test timed out");
    end
endmodule
