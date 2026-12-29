// Simulation model of an FT232H in synchronous FIFO mode, for testbenches only:
// its 60 MHz clock, the bus, and the PC behind it as two byte streams.
//
// It goes by the datasheet (DS_FT232H, section 4.4 and table 4.1) and by what
// is on its pins, never by what the design under test means to do. Every
// violation prints a message and adds one to `errors`; a testbench passes
// only if that is zero at the end. It checks:
//   - RD#, WR#, OE# and, when a byte is given, the data pins and their driver:
//     still for T_SETUP before the clock edge, and not changed at it;
//   - OE# low at the edge before the first with RD# low;
//   - never both sides driving the data pins, at any moment;
//   - WR# only while the other side drives and OE# is high.
// And it makes life hard, as it is allowed to:
//   - RXF#, TXE# and read data change anywhere from 0 to T_OUT after the edge,
//     and the data pins carry rubbish until then, and whenever RXF# is high;
//   - RXF# and TXE# go high at random in the middle of a burst (gap_rx,
//     gap_tx: in how many of 256 clocks), beside when a buffer is empty or
//     full, and may come back in the next clock.
//
// The data pins are split into in / out as on the design; data_i_oe says
// whether the other side drives.
//
// `run` is the PC's program having the mode switched on: without it there is
// no clock, and both flags are high.
/* verilator lint_off BLKSEQ */
/* verilator lint_off MULTIDRIVENPROC */
/* verilator lint_off PROCASSINIT */
/* verilator lint_off ZERODLY */
module ft232h_model #(
    parameter int unsigned BUFFER   = 1024,   // bytes each way (AN_130: two of 512)
    parameter int unsigned T_OUT_PS   = 9000,
    parameter int unsigned T_SETUP_PS = 7500
) (
    input  logic        run,
    output logic        clkout,

    output logic [7:0]  data_o,
    output logic        data_o_oe,
    input  logic [7:0]  data_i,
    input  logic        data_i_oe,
    output logic        rxf_n,
    output logic        txe_n,
    input  logic        rd_n,
    input  logic        wr_n,
    input  logic        oe_n,

    // The PC's two streams. A byte moves at a rising edge of clkout with valid
    // and ready high.
    input  logic [7:0]  pc_out_data,    // PC -> FPGA
    input  logic        pc_out_valid,
    output logic        pc_out_ready,
    output logic [7:0]  pc_in_data,     // FPGA -> PC
    output logic        pc_in_valid,
    input  logic        pc_in_ready,

    input  logic [7:0]  gap_rx,
    input  logic [7:0]  gap_tx,
    output int unsigned errors,
    output int unsigned reads,          // bytes moved over the bus
    output int unsigned writes,
    output int unsigned refused         // edges with WR# low and TXE# high
);
    localparam realtime HALF = 8.333ns;

    logic [7:0] to_fpga [$];
    logic [7:0] to_pc   [$];
    logic [7:0] data_val;

    task automatic fail(input string msg);
        errors = errors + 1;
        if (errors <= 20) $display("[ft232h_model %0t] ERROR: %s", $realtime, msg);
    endtask

    initial begin
        errors = 0; reads = 0; writes = 0; refused = 0;
        clkout = 1'b0;
        rxf_n = 1'b1; txe_n = 1'b1;
        data_val = 8'hxx;
        data_o_oe = 1'b0;
        pc_out_ready = 1'b0; pc_in_valid = 1'b0;
        forever begin
            if (run) begin
                #HALF clkout = 1'b1;
                #HALF clkout = 1'b0;
            end else begin
                wait (run);
            end
        end
    end

    // ---- when the other side's pins last changed ---------------------------------
    realtime t_rd = 0, t_wr = 0, t_oe = 0, t_data = 0, t_drive = 0;
    always @(rd_n)      t_rd    = $realtime;
    always @(wr_n)      t_wr    = $realtime;
    always @(oe_n)      t_oe    = $realtime;
    always @(data_i)    t_data  = $realtime;
    always @(data_i_oe) t_drive = $realtime;

    task automatic settled(input realtime changed, input string pin);
        if ($realtime > 100ns && $realtime - changed < T_SETUP_PS * 1ps)
            fail($sformatf("%s changed %0.2f ns before the clock edge", pin, ($realtime - changed) / 1ns));
    endtask

    // ---- the data pins -------------------------------------------------------------
    // The driver follows OE# after up to T_OUT.
    always @(oe_n) data_o_oe <= #(delay()) !oe_n;
    assign data_o = data_val;

    always @(data_i_oe, data_o_oe)
        if (data_i_oe && data_o_oe) fail("both sides drive the data pins");

    function automatic realtime delay();
        return ($urandom_range(T_OUT_PS, 100)) * 1ps;
    endfunction

    // ---- the clock edge ----------------------------------------------------------------
    logic oe_n_last = 1'b1;
    logic rxf_next, txe_next;
    logic [7:0] garbage;

    always @(posedge clkout) begin
        settled(t_rd, "RD#");
        settled(t_wr, "WR#");
        settled(t_oe, "OE#");

        if (!rd_n && oe_n)               fail("RD# low with OE# high");
        if (!rd_n && !oe_n && oe_n_last) fail("RD# low at the same edge as OE#");
        if (!wr_n && !oe_n)              fail("WR# low with OE# low");
        if (!wr_n && !data_i_oe)         fail("WR# low and nobody drives the data pins");
        if (!wr_n && !rd_n)              fail("RD# and WR# low together");
        oe_n_last = oe_n;

        // The PC's side of the buffers, by what was offered before this edge.
        if (pc_out_valid && pc_out_ready) to_fpga.push_back(pc_out_data);
        if (pc_in_valid && pc_in_ready)   void'(to_pc.pop_front());

        // The bus.
        if (!rd_n && !rxf_n) begin
            void'(to_fpga.pop_front());
            reads = reads + 1;
        end
        if (!wr_n) begin
            settled(t_data,  "data");
            settled(t_drive, "the data pins' driver");
            if (txe_n) begin
                refused = refused + 1;
            end else begin
                to_pc.push_back(data_i);
                writes = writes + 1;
            end
        end

        // What the pins show from now on.
        rxf_next = (to_fpga.size() == 0)      || ($urandom_range(255) < 32'(gap_rx));
        txe_next = (to_pc.size() >= BUFFER)   || ($urandom_range(255) < 32'(gap_tx));
        garbage   = 8'($urandom);
        data_val <= #10ps garbage;
        rxf_n    <= #(delay()) rxf_next;
        txe_n    <= #(delay()) txe_next;
        data_val <= #(delay()) rxf_next ? ~garbage : to_fpga[0];

        pc_out_ready <= (to_fpga.size() < BUFFER);
        pc_in_valid  <= (to_pc.size() != 0);
        pc_in_data   <= (to_pc.size() != 0) ? to_pc[0] : 8'hxx;
    end

    // The mode switched off: no clock, both flags high, the buffers lost.
    always @(negedge run) begin
        rxf_n <= #20ns 1'b1;
        txe_n <= #20ns 1'b1;
        to_fpga.delete();
        to_pc.delete();
        pc_out_ready <= 1'b0;
        pc_in_valid  <= 1'b0;
    end
endmodule
