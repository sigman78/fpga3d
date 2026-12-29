// A FIFO of many block RAMs: one clock, valid/ready on both sides, words come
// out in the order they went in, one a clock if nobody waits.
//
// fifo_sync does the same and is smaller, but its next read address depends on
// out_ready in the same clock, and its RAMs' output goes straight to whoever
// takes it. With 16 RAMs, spread over a good part of the chip, neither fits
// into 12 ns. Here every wire to the RAMs and from them has a clock of its own:
//
//   in -> wr_* -> RAMs -> word -> near -> a small FIFO -> out
//            (registers)  (RAM)  (registers)  (LUTs)
//
// Since a word takes three clocks from a RAM to the small FIFO, it cannot be
// asked for when the reader wants it. It is asked for ahead: as long as fewer
// than AHEAD words are on their way or in the small FIFO, the next one is read.
// So there is always a place for it, and the way there needs no "wait".
//
// A word needs 6 clocks from the input to the output of an empty FIFO. The
// RAMs hold DEPTH words (one less if there was a pause before the last), and
// AHEAD more can be on the way out.
module fifo_deep #(
    parameter int unsigned WIDTH = 8,
    parameter int unsigned DEPTH = 32768,   // power of two, at least 4

    localparam int unsigned AW    = $clog2(DEPTH),
    localparam int unsigned AHEAD = 8       // a word is counted for 5 clocks if it is taken at once
) (
    input  logic             clk,
    input  logic             rst,       // synchronous, active high

    input  logic [WIDTH-1:0] in_data,
    input  logic             in_valid,
    output logic             in_ready,  // from a flip-flop

    output logic [WIDTH-1:0] out_data,  // from flip-flops, both
    output logic             out_valid,
    input  logic             out_ready
);
    if (DEPTH < 4 || DEPTH != (1 << AW)) begin : g_check
        $error("fifo_deep: DEPTH must be a power of two, at least 4");
    end

    // ---- in ----------------------------------------------------------------
    logic             wr_en;
    logic [AW-1:0]    wr_addr, wr_next;
    logic [WIDTH-1:0] wr_data;
    logic [AW:0]      free;         // places no word has been taken for
    logic             fetch;        // a word is read in this clock, and its place is free again

    wire push = in_valid && in_ready;

    always_ff @(posedge clk) begin
        wr_addr <= wr_next;
        wr_data <= in_data;
        if (rst) begin
            wr_en    <= 1'b0;
            wr_next  <= '0;
            free     <= (AW + 1)'(DEPTH);
            in_ready <= 1'b0;
        end else begin
            wr_en    <= push;
            wr_next  <= wr_next + AW'(push);
            free     <= free - (AW + 1)'(push) + (AW + 1)'(fetch);
            // Two, since a word may be coming in now.
            in_ready <= (free >= (AW + 1)'(2));
        end
    end

    // ---- out ---------------------------------------------------------------
    logic [AW-1:0]          rd_addr;
    logic [AW:0]            waiting;    // words in the RAMs
    logic [$clog2(AHEAD):0] ahead;      // words fetched and not yet taken from the output
    logic [WIDTH-1:0]       word, near;
    logic                   word_valid, near_valid;

    wire pop = out_valid && out_ready;

    assign fetch = (waiting != '0) && (ahead != ($clog2(AHEAD) + 1)'(AHEAD));

    always_ff @(posedge clk) begin
        near <= word;
        if (rst) begin
            rd_addr    <= '0;
            waiting    <= '0;
            ahead      <= '0;
            word_valid <= 1'b0;
            near_valid <= 1'b0;
        end else begin
            rd_addr    <= rd_addr + AW'(fetch);
            // A word counts from the clock after it was written, so that no
            // place is read while it is written.
            waiting    <= waiting + (AW + 1)'(wr_en) - (AW + 1)'(fetch);
            ahead      <= ahead + ($clog2(AHEAD) + 1)'(fetch) - ($clog2(AHEAD) + 1)'(pop);
            word_valid <= fetch;
            near_valid <= word_valid;
        end
    end

    ram_dual_clock #(.WIDTH(WIDTH), .DEPTH(DEPTH)) u_ram (
        .wr_clk(clk), .wr_en, .wr_addr, .wr_data,
        .rd_clk(clk), .rd_addr, .rd_data(word)
    );

    logic near_ready;

    fifo_sync #(.WIDTH(WIDTH), .DEPTH(AHEAD), .STYLE("distributed")) u_out (
        .clk, .rst,
        .in_data(near), .in_valid(near_valid), .in_ready(near_ready),
        .out_data, .out_valid, .out_ready
    );

    promise a_fetched_word_finds_a_place (.clk, .rst, .kept(!(near_valid && !near_ready)));

`ifdef FORMAL
    /* verilator lint_off PROCASSINIT */
    logic f_past_valid = 1'b0;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge clk) f_past_valid <= 1'b1;

    // Words are numbered as they come in, fetched and taken; the numbers start
    // again at 0 long after a word has left (never more than DEPTH + AHEAD are
    // inside).
    localparam int unsigned NW = AW + 5;
    logic [NW-1:0] f_in, f_fetched, f_out;
    always_ff @(posedge clk) begin
        if (rst) {f_in, f_fetched, f_out} <= '0;
        else begin
            f_in      <= f_in      + NW'(push);
            f_fetched <= f_fetched + NW'(fetch);
            f_out     <= f_out     + NW'(pop);
        end
    end

    // One number, any, held for ever, and the word that had it last.
    logic [NW-1:0]    f_number;
    logic [WIDTH-1:0] f_data;
    always_ff @(posedge clk) begin
        f_number <= f_number;
        if (push && f_in == f_number) f_data <= in_data;
    end
    wire [NW-1:0] f_stored   = f_in - f_fetched;            // in wr_* and the RAMs
    wire [NW-1:0] f_offset   = f_number - f_fetched;        // how many of those are before it
    wire [NW-1:0] f_small    = f_fetched - NW'(word_valid) - NW'(near_valid) - f_out;   // in the small FIFO
    wire [NW-1:0] f_offset_s = f_number - f_out;

    logic f_was_full;
    always_ff @(posedge clk) begin
        if (rst) f_was_full <= 1'b0;
        else if (f_stored == NW'(DEPTH - 1) && ahead == ($clog2(AHEAD) + 1)'(AHEAD)) f_was_full <= 1'b1;
    end

    always_ff @(posedge clk) begin
        if (!f_past_valid) assume (rst);
        else begin
            // The counters agree with each other: nothing lost, nothing twice,
            // never more than there is room for.
            assert (f_stored == NW'(waiting) + NW'(wr_en));
            assert (NW'(free) == NW'(DEPTH) - f_stored);
            assert (f_stored <= NW'(DEPTH));
            assert (!in_ready || free != '0);
            assert (NW'(ahead) == f_fetched - f_out);
            assert (ahead <= ($clog2(AHEAD) + 1)'(AHEAD));
            assert (f_small <= NW'(AHEAD));
            assert (NW'(word_valid) + NW'(near_valid) <= NW'(ahead));
            assert (wr_next == f_in[AW-1:0]);
            assert (rd_addr == f_fetched[AW-1:0]);
            if (wr_en) assert (wr_addr == wr_next - 1'b1);
            assert (u_out.rd_ptr == f_out[$clog2(AHEAD):0]);
            assert (u_out.count == f_small[$clog2(AHEAD):0]);
            assert (!near_valid || near_ready);
            // No place is read while it is written (see ram_dual_clock.sv).
            assert (!(fetch && wr_en && wr_addr == rd_addr));

            // The word with the number is what it was, wherever it is.
            if (f_offset < f_stored) begin
                if (wr_en && f_number == f_in - 1'b1) assert (wr_data == f_data);
                else                                  assert (u_ram.mem[f_number[AW-1:0]] == f_data);
            end
            if (word_valid && f_number == f_fetched - 1'b1)                   assert (word == f_data);
            if (near_valid && f_number == f_fetched - 1'b1 - NW'(word_valid)) assert (near == f_data);
            if (f_offset_s < f_small) assert (u_out.mem[f_number[$clog2(AHEAD)-1:0]] == f_data);
            if (out_valid && f_number == f_out) assert (out_data == f_data);
        end

        // A word offered and not taken stays, unchanged.
        if (f_past_valid && !$past(rst) && $past(out_valid) && !$past(out_ready)) begin
            assert (out_valid);
            assert (out_data == $past(out_data));
        end

        cover (f_past_valid && f_was_full && f_in == f_out && !out_valid);
        cover (f_past_valid && push && fetch && pop);
    end
`endif
endmodule
