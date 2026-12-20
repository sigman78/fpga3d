// A queue whose reader can go back: where the rasteriser's pixels wait when
// a texture block has to be fetched for one of them.
//
// Entries come in at one end whenever the writer has one; there is no "full"
// (the writer keeps count: there must never be more than DEPTH entries that
// are not yet `done`). At the other end they are shown one after the other,
// a new one every clock while there are any and `hold` is low. Showing an
// entry does not remove it. That takes `done`, one clock for each entry, in
// the order they were shown, whenever the reader has made use of one.
//
// `back`, for one clock, is the reader saying: the entries shown since the
// last `done` could not be used after all. Whatever is being read is
// dropped, and the showing starts again from the oldest entry that is not
// `done`. So the reader may look at entries ahead of the one it is stuck
// on, at full speed, and lose nothing but a few clocks when it has to stop.
//
// Three places are counted: where the next entry is written (wr), which
// entry is read next (rd), and the oldest one not done (first). Going back
// is rd <= first. An entry is read from the memory in one clock, put into
// the output register in the next and shown in the one after.
module rast_queue #(
    parameter int unsigned WIDTH = 92,
    parameter int unsigned DEPTH = 64       // a power of two, at least 4
) (
    input  logic             clk,
    input  logic             rst,        // synchronous, active high

    input  logic             in_valid,   // an entry: always taken
    input  logic [WIDTH-1:0] in_data,

    input  logic             hold,       // do not go on to further entries
    input  logic             back,       // one clock: start again from the oldest entry not `done`
    output logic             out_valid,  // an entry
    output logic [WIDTH-1:0] out_data,
    input  logic             done        // one clock: the oldest entry shown is not needed again
);
    localparam int unsigned PW = $clog2(DEPTH);

    if (DEPTH < 4 || (DEPTH & (DEPTH - 1)) != 0) begin : g_check
        $error("rast_queue: DEPTH must be a power of two, at least 4");
    end

    // One bit wider than a place in the memory, as in fifo_sync: wr - first
    // is then the number of entries, 0 to DEPTH.
    logic [PW:0] wr, rd, first;

    logic             read_q;     // an entry was read from the memory in the clock before
    logic [WIDTH-1:0] ram_q;      // and this is it

    wire go = !hold && !back && (rd != wr);

    ram_dual_clock #(.WIDTH(WIDTH), .DEPTH(DEPTH)) u_ram (
        .wr_clk (clk),
        .wr_en  (in_valid),
        .wr_addr(wr[PW-1:0]),
        .wr_data(in_data),
        .rd_clk (clk),
        .rd_addr(rd[PW-1:0]),
        .rd_data(ram_q)
    );

    always_ff @(posedge clk) begin
        if (in_valid) wr    <= wr + (PW + 1)'(1);
        if (done)     first <= first + (PW + 1)'(1);

        read_q    <= go;
        out_valid <= read_q && !back;
        out_data  <= ram_q;
        if (back)    rd <= first + (PW + 1)'(done);
        else if (go) rd <= rd + (PW + 1)'(1);

        if (rst) begin
            wr        <= '0;
            rd        <= '0;
            first     <= '0;
            read_q    <= 1'b0;
            out_valid <= 1'b0;
        end
    end

    // ---- what the user promises ------------------------------------------------------
    // Assumed in the proof below, checked in simulation (rtl/common/promise.sv),
    // and not in the hardware: nothing else uses f_count and f_shown.
    //
    // How many entries there are, and how many have been shown since the
    // last `done` or `back` without being `done` yet.
    wire [PW:0] f_count = wr - first;
    logic [PW:0] f_shown;

    always_ff @(posedge clk) begin
        if (rst || back) f_shown <= '0;
        else             f_shown <= f_shown + (PW + 1)'(out_valid) - (PW + 1)'(done);
    end

    // Never more than DEPTH entries; `done` only for an entry that has been
    // shown; and not together with `back`.
    promise never_over_full      (.clk, .rst, .kept(!(in_valid && f_count == (PW + 1)'(DEPTH))));
    promise done_only_when_shown (.clk, .rst, .kept(!(done && f_shown == '0)));
    promise done_not_with_back   (.clk, .rst, .kept(!(done && back)));

`ifdef FORMAL
    /* verilator lint_off PROCASSINIT */
    logic f_past_valid = 1'b0;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge clk) f_past_valid <= 1'b1;

    // The solver picks one place in the memory, any place, and keeps it
    // (as in fifo_sync). f_data is the word most recently written there.
    logic [PW-1:0]    f_slot;
    logic [WIDTH-1:0] f_data;

    always_ff @(posedge clk) begin
        f_slot <= f_slot;
        if (in_valid && wr[PW-1:0] == f_slot) f_data <= in_data;
    end

    wire [PW-1:0] f_offset   = f_slot - first[PW-1:0];
    wire          f_occupied = ({1'b0, f_offset} < f_count);

    // Which entry is in each stage of the reading: its place, counted like rd.
    logic [PW:0] f_read_at, f_out_at;

    always_ff @(posedge clk) begin
        f_read_at <= rd;
        f_out_at  <= f_read_at;
    end

    always_ff @(posedge clk) begin
        if (!f_past_valid) assume (rst);

        if (f_past_valid && !rst) begin
            // (With the user's three promises above.)
            // The reading never passes the writing, and is where the counts say.
            assert (f_count <= (PW + 1)'(DEPTH));
            assert (rd - first <= f_count);
            assert (rd - first == f_shown + (PW + 1)'(out_valid) + (PW + 1)'(read_q));
            assert (f_shown <= rd - first);      // (the line above, without wrapping around)

            // The entry shown is the next one in order: the oldest not done,
            // plus those shown since. So what is `done` is always the oldest.
            if (out_valid) assert (f_out_at == first + f_shown);
            if (read_q)    assert (f_read_at == first + f_shown + (PW + 1)'(out_valid));

            // And it is the word that was written there.
            if (f_occupied) assert (u_ram.mem[f_slot] == f_data);
            if (read_q && f_read_at[PW-1:0] == f_slot)   assert (ram_q == f_data);
            if (out_valid && f_out_at[PW-1:0] == f_slot) assert (out_data == f_data);
        end
    end

    // Reachable: full; an entry shown, sent back and shown again; reading
    // at full speed.
    logic f_was_back;
    always_ff @(posedge clk) begin
        if (rst)       f_was_back <= 1'b0;
        else if (back) f_was_back <= f_shown != '0;
    end

    always_ff @(posedge clk) begin
        if (f_past_valid && !rst) begin
            cover (f_count == (PW + 1)'(DEPTH));
            cover (f_was_back && out_valid && $past(out_valid) && done);
            cover (first == (PW + 1)'(DEPTH + 2));
        end
    end
`endif
endmodule
