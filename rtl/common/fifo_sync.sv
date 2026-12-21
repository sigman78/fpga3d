// Synchronous FIFO: one clock, valid/ready on both sides.
//
// Words go in when in_valid && in_ready, and come out in the same order when
// out_valid && out_ready. out_data shows the oldest word whenever out_valid is
// high and holds still until it is taken.
//
// The storage is written and read in the plain "write on clock, read on clock"
// style that maps onto block RAM. Because such a RAM delivers data one clock
// after the address, the read address is always the slot that will be at the
// head after this clock, and a word written into an empty FIFO shows up at the
// output two clocks later.
//
// STYLE says where synthesis puts the storage and changes nothing else:
// "auto" leaves it the choice, which for all but the smallest is a block RAM,
// whose output comes late in the clock (5.8 ns after the edge on the ECP5).
// With "distributed" the storage is in LUTs and out_data in flip-flops of
// its own (0.5 ns): for a small FIFO whose output has far to go.
module fifo_sync #(
    parameter int unsigned WIDTH = 8,
    parameter int unsigned DEPTH = 16,  // power of two, at least 2
    /* verilator lint_off UNUSEDPARAM */
    parameter              STYLE = "auto"   // (an attribute of the storage: only synthesis reads it)
    /* verilator lint_on UNUSEDPARAM */
) (
    input  logic             clk,
    input  logic             rst,       // synchronous, active high

    input  logic [WIDTH-1:0] in_data,
    input  logic             in_valid,
    output logic             in_ready,  // low when full

    output logic [WIDTH-1:0] out_data,
    output logic             out_valid, // low when empty
    input  logic             out_ready
);
    localparam int unsigned AW = $clog2(DEPTH);

    if (DEPTH < 2 || DEPTH != (1 << AW)) begin : g_check
        $error("fifo_sync: DEPTH must be a power of two, at least 2");
    end

    (* ram_style = STYLE *)
    logic [WIDTH-1:0] mem [DEPTH];

    // Pointers carry one bit more than the address. Equal pointers mean empty;
    // pointers that differ by DEPTH (same address, different top bit) mean full.
    logic [AW:0] wr_ptr, rd_ptr;
    wire  [AW:0] count = wr_ptr - rd_ptr;

    wire         push        = in_valid && in_ready;
    wire         pop         = out_valid && out_ready;
    wire  [AW:0] rd_ptr_next = rd_ptr + (AW + 1)'(pop);

    assign in_ready = (count != (AW + 1)'(DEPTH));

    always_ff @(posedge clk) begin
        if (push) mem[wr_ptr[AW-1:0]] <= in_data;
        out_data <= mem[rd_ptr_next[AW-1:0]];
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            wr_ptr    <= '0;
            rd_ptr    <= '0;
            out_valid <= 1'b0;
        end else begin
            wr_ptr <= wr_ptr + (AW + 1)'(push);
            rd_ptr <= rd_ptr_next;
            // Compared against wr_ptr before this clock's push: a word being
            // written right now is not readable from the RAM until next clock.
            out_valid <= (wr_ptr != rd_ptr_next);
        end
    end

`ifdef FORMAL
    /* verilator lint_off PROCASSINIT */
    logic f_past_valid = 1'b0;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge clk) f_past_valid <= 1'b1;

    // The solver picks one storage slot, any slot, and keeps it fixed. Proving
    // the properties for that slot proves them for every slot. f_slot is a
    // register with no reset that only ever reloads itself: a formal tool may
    // start it at any value, and it then never changes.
    logic [AW-1:0]    f_slot;
    logic [WIDTH-1:0] f_data;  // the word most recently written to f_slot

    always_ff @(posedge clk) begin
        f_slot <= f_slot;
        if (push && wr_ptr[AW-1:0] == f_slot) f_data <= in_data;
    end

    // f_slot holds a word that has been written and not yet read.
    wire [AW-1:0] f_offset   = f_slot - rd_ptr[AW-1:0];
    wire          f_occupied = ({1'b0, f_offset} < count);

    logic f_was_full;
    always_ff @(posedge clk) begin
        if (rst)            f_was_full <= 1'b0;
        else if (!in_ready) f_was_full <= 1'b1;
    end

    always_ff @(posedge clk) begin
        if (!f_past_valid) assume (rst);

        // Invariants: facts about the state itself, true in every clock after
        // the first. Induction starts from any state that satisfies these, so
        // they must be strong enough to exclude impossible states such as a
        // read pointer that has overtaken the write pointer.
        if (f_past_valid) begin
            // Never more words than slots, and nothing offered when empty.
            assert (count <= (AW + 1)'(DEPTH));
            if (out_valid) assert (count != '0);

            // Data integrity: a waiting word sits unchanged in the RAM, and the
            // word offered at the output is the one that was written to its slot.
            if (f_occupied) assert (mem[f_slot] == f_data);
            if (out_valid && rd_ptr[AW-1:0] == f_slot) assert (out_data == f_data);
        end

        // Step properties: how this clock relates to the previous one.
        if (f_past_valid && !$past(rst)) begin
            // Pointers move one step at a time, only on a push or a pop.
            assert (wr_ptr == $past(wr_ptr) + (AW + 1)'($past(push)));
            assert (rd_ptr == $past(rd_ptr) + (AW + 1)'($past(pop)));

            // out_valid is exactly "something was in here one clock ago".
            assert (out_valid == ($past(wr_ptr) != rd_ptr));

            // Handshake rule for a source: once offered, a word stays offered,
            // unchanged, until it is taken.
            if ($past(out_valid) && !$past(out_ready)) begin
                assert (out_valid);
                assert (out_data == $past(out_data));
            end
        end

        // The FIFO can be filled completely and then drained to empty.
        cover (f_past_valid && f_was_full && count == '0 && !out_valid);
        // A push and a pop can happen in the same clock.
        cover (f_past_valid && push && pop);
    end
`endif
endmodule
