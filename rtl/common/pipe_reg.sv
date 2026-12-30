// Pipeline register for a valid/ready stream: storage between two stages, so
// that the data and valid seen by the next stage come straight from
// flip-flops. Used where the source is slow to produce its data within the
// clock (a block RAM output takes about 6 ns), to give the logic after it a
// full period again. In both forms a steady stream passes one word per clock.
//
// REGISTER_READY = 0: one word of storage. A word moves in whenever the
// register is empty or is being emptied in the same clock. Only data and valid
// are registered; in_ready still depends on out_ready directly.
//
// REGISTER_READY = 1: in_ready comes straight from a flip-flop too, so no
// signal crosses this module within a clock in either direction. That takes a
// second word of storage (this form is often called a skid buffer): when the
// next stage stops, in_ready can only follow a clock later, and the word that
// arrives in between has to go somewhere. It goes into the spare register,
// and in_ready is simply "the spare register is empty".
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
    logic             spare_valid;  // REGISTER_READY only: a second word is waiting
    logic [WIDTH-1:0] spare_data;

    if (REGISTER_READY) begin : g_skid
        assign in_ready = !spare_valid;

        always_ff @(posedge clk) begin
            if (rst) begin
                out_valid   <= 1'b0;
                spare_valid <= 1'b0;
            end else if (spare_valid) begin
                // Full. When the front word is taken, the spare one moves up.
                if (out_ready) spare_valid <= 1'b0;
            end else if (in_valid) begin
                // A word arrives: behind a front word that stays, it goes into
                // the spare register; otherwise it becomes the front word.
                if (out_valid && !out_ready) spare_valid <= 1'b1;
                else                         out_valid   <= 1'b1;
            end else if (out_ready) begin
                out_valid <= 1'b0;
            end

            // The data moves whether or not there is a word: what is in a register that is
            // not valid does not matter. So in_valid, which often comes late, has only
            // the two flip-flops above to reach and not the enable of every data bit.
            if (!spare_valid)            spare_data <= in_data;
            if (!out_valid || out_ready) out_data   <= spare_valid ? spare_data : in_data;
        end
    end else begin : g_plain
        assign in_ready    = !out_valid || out_ready;
        assign spare_valid = 1'b0;
        assign spare_data  = '0;
        wire _unused = &{1'b0, spare_valid, spare_data};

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
    end

`ifdef FORMAL
    /* verilator lint_off PROCASSINIT */
    logic f_past_valid = 1'b0;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge clk) f_past_valid <= 1'b1;

    // The proof's own queue of the words inside, oldest in f_word[0]: a word
    // taken in is appended, a word taken out removes the oldest and moves the
    // other up. The module must offer exactly what this queue says.
    logic [1:0]       f_count;
    logic [WIDTH-1:0] f_word [2];

    wire f_in  = in_valid && in_ready;
    wire f_out = out_valid && out_ready;

    always_ff @(posedge clk) begin
        if (rst) begin
            f_count <= 2'd0;
        end else begin
            f_count <= f_count + 2'(f_in) - 2'(f_out);
            if (f_out) f_word[0] <= f_word[1];
            if (f_in)  f_word[f_count[0] ^ f_out] <= in_data;  // behind what stays
        end
    end

    always_ff @(posedge clk) begin
        if (!f_past_valid) assume (rst);

        if (f_past_valid && !$past(rst)) begin
            // What is offered is the oldest word taken in and not yet passed
            // on: nothing lost, nothing twice, nothing out of order.
            assert (f_count <= 2'd2);
            assert (out_valid == (f_count != 2'd0));
            if (out_valid) assert (out_data == f_word[0]);
            assert (spare_valid == (f_count == 2'd2));
            if (spare_valid) assert (spare_data == f_word[1]);

            // A word offered and not taken stays, unchanged.
            if ($past(out_valid && !out_ready)) begin
                assert (out_valid);
                assert (out_data == $past(out_data));
            end
            // A word taken in is offered in the next clock unless one is
            // ahead of it: the register adds one clock and no more.
            if ($past(f_in) && $past(f_count) == 2'd0) begin
                assert (out_valid);
                assert (out_data == $past(in_data));
            end
        end

        if (REGISTER_READY) begin
            // Nothing crosses within a clock: in_ready is "the spare register
            // is empty" and no more.
            assert (in_ready == !spare_valid);
            // The spare register is used, and emptied again.
            cover (f_past_valid && !rst && $past(spare_valid) && !spare_valid && out_valid);
        end else begin
            assert (!spare_valid);
        end

        // One word per clock passes through when neither side pauses.
        cover (f_past_valid && !$past(rst) && !$past(rst, 2)
               && $past(f_in && f_out, 2) && $past(f_in && f_out) && f_in && f_out);
    end
`endif
endmodule
