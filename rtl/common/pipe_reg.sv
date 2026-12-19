// Pipeline register for a valid/ready stream: one word of storage between
// two stages, so that the data and valid seen by the next stage come straight
// from flip-flops. Used where the source is slow to produce its data within
// the clock (a block RAM output takes about 6 ns), to give the logic after it
// a full period again.
//
// REGISTER_READY = 0: a word moves in whenever the register is empty or is
// being emptied in the same clock, so a steady stream still passes one word
// per clock. Only data and valid are registered; in_ready still depends on
// out_ready directly.
//
// REGISTER_READY = 1: a word moves in only when the register is empty. Now
// in_ready comes straight from a flip-flop too, so no signal crosses this
// module within a clock in either direction; the price is at most one word
// every two clocks. Right for a consumer that is slower than that anyway.
module pipe_reg #(
    parameter int unsigned WIDTH          = 8,
    parameter bit          REGISTER_READY = 1'b0
) (
    input  logic             clk,
    input  logic             rst,       // synchronous, active high

    input  logic [WIDTH-1:0] in_data,
    input  logic             in_valid,
    output logic             in_ready,

    output logic [WIDTH-1:0] out_data,
    output logic             out_valid,
    input  logic             out_ready
);
    assign in_ready = !out_valid || (!REGISTER_READY && out_ready);

    always_ff @(posedge clk) begin
        if (rst) begin
            out_valid <= 1'b0;
        end else if (in_ready) begin
            out_valid <= in_valid;
            out_data  <= in_data;
        end else if (out_ready) begin
            out_valid <= 1'b0;  // taken, and nothing could move in this clock
        end
    end

`ifdef FORMAL
    /* verilator lint_off PROCASSINIT */
    logic f_past_valid = 1'b0;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge clk) f_past_valid <= 1'b1;

    always_ff @(posedge clk) begin
        if (!f_past_valid) assume (rst);

        if (f_past_valid && !$past(rst)) begin
            // A word taken in is the word offered next, and nothing else is.
            if ($past(in_valid && in_ready)) begin
                assert (out_valid);
                assert (out_data == $past(in_data));
            end
            // A word offered and not taken stays, unchanged.
            if ($past(out_valid && !out_ready)) begin
                assert (out_valid);
                assert (out_data == $past(out_data));
            end
            // Once taken, with nothing new coming in, the register is empty.
            if ($past(out_valid && out_ready) && !$past(in_valid)) assert (!out_valid);
            if (!$past(out_valid) && !$past(in_valid)) assert (!out_valid);
        end

        if (REGISTER_READY) begin
            // Nothing crosses within a clock: in_ready is "empty" and no more.
            assert (in_ready == !out_valid);
            // A word goes out every second clock when neither side pauses.
            cover (f_past_valid && !$past(rst) && $past(out_valid && out_ready, 2) && !$past(rst, 2)
                   && out_valid && out_ready);
        end else begin
            // One word per clock passes through when neither side pauses.
            cover (f_past_valid && !$past(rst) && $past(in_valid && in_ready && out_valid && out_ready)
                   && in_valid && in_ready && out_valid && out_ready);
        end
    end
`endif
endmodule
