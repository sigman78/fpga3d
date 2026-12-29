// FIFO between two clocks that have nothing to do with each other: valid/ready
// on both sides, words written on wr_clk come out in the same order on rd_clk.
//
// Each side counts its own words in a pointer and has to know how far the
// other side is. A binary pointer cannot be handed across: from 7 to 8 four
// bits change, and a flip-flop on the other clock that looks at that moment
// may see any mix of old and new, so any number. In a Gray code one bit
// changes from each number to the next, and whoever looks at that moment sees
// the old number or the new one. Both are safe: what a side knows about the
// other is only ever late, so the writer may think the FIFO fuller than it is
// and the reader emptier, never the other way round.
//
// in_room is the number of free words as the writer knows it: at least that
// many more fit. It is for a source that cannot stop at once
// (rtl/host/ft245_bus.sv). It goes down in the clock after a word goes in and
// up a few clocks after one is taken out.
//
// The storage is a block RAM with the same timing as fifo_sync's: the read
// address is always the word that will be at the head after this clock. The
// word that is being written is never one that the reader takes as valid.
//
// Resets. Both sides must be reset by the same event, each through its own
// reset_sync. They act at once, without a clock, because one of the two
// clocks may be standing still (the FT232H's does until a PC program turns
// it on): a side that was reset would otherwise see the other's old pointer
// and take it for words. Which side leaves reset first does not matter.
module fifo_async #(
    parameter int unsigned WIDTH = 8,
    parameter int unsigned DEPTH = 2048,  // power of two, at least 4

    localparam int unsigned AW = $clog2(DEPTH)
) (
    input  logic             wr_clk,
    input  logic             wr_rst,     // asserted without a clock, released on wr_clk
    input  logic [WIDTH-1:0] in_data,
    input  logic             in_valid,
    output logic             in_ready,   // low when full
    output logic [AW:0]      in_room,    // free words, 0 to DEPTH

    input  logic             rd_clk,
    input  logic             rd_rst,     // asserted without a clock, released on rd_clk
    output logic [WIDTH-1:0] out_data,
    output logic             out_valid,  // low when empty
    input  logic             out_ready
);
    if (DEPTH < 4 || DEPTH != (1 << AW)) begin : g_check
        $error("fifo_async: DEPTH must be a power of two, at least 4");
    end

    function automatic logic [AW:0] to_gray(input logic [AW:0] value);
        return value ^ (value >> 1);
    endfunction

    function automatic logic [AW:0] from_gray(input logic [AW:0] gray);
        logic [AW:0] value;
        for (int i = 0; i <= int'(AW); i++) value[i] = ^(gray >> i);
        return value;
    endfunction

    // As in fifo_sync, a pointer has one bit more than the address: equal
    // pointers mean empty, pointers DEPTH apart mean full. The Gray copies are
    // registers of their own, since a value must come straight from flip-flops
    // to be looked at by another clock.
    logic [AW:0] wr_ptr, wr_gray;
    logic [AW:0] rd_ptr, rd_gray;

    // ---- writer ------------------------------------------------------------
    logic [AW:0] rd_gray_meta, rd_gray_wr;  // the reader's pointer, two flip-flops
    logic [AW:0] rd_ptr_wr;                 // and in binary, a clock later

    wire         push        = in_valid && in_ready;
    wire  [AW:0] wr_ptr_next = wr_ptr + (AW + 1)'(push);

    assign in_room  = (AW + 1)'(DEPTH) - (wr_ptr - rd_ptr_wr);
    assign in_ready = (in_room != '0);

    always_ff @(posedge wr_clk or posedge wr_rst) begin
        if (wr_rst) begin
            wr_ptr       <= '0;
            wr_gray      <= '0;
            rd_gray_meta <= '0;
            rd_gray_wr   <= '0;
            rd_ptr_wr    <= '0;
        end else begin
            wr_ptr       <= wr_ptr_next;
            wr_gray      <= to_gray(wr_ptr_next);
            rd_gray_meta <= rd_gray;
            rd_gray_wr   <= rd_gray_meta;
            rd_ptr_wr    <= from_gray(rd_gray_wr);
        end
    end

    // ---- reader ------------------------------------------------------------
    logic [AW:0] wr_gray_meta, wr_gray_rd;  // the writer's pointer, two flip-flops

    wire         pop         = out_valid && out_ready;
    wire  [AW:0] rd_ptr_next = rd_ptr + (AW + 1)'(pop);
    wire  [AW:0] rd_gray_next = to_gray(rd_ptr_next);

    always_ff @(posedge rd_clk or posedge rd_rst) begin
        if (rd_rst) begin
            rd_ptr       <= '0;
            rd_gray      <= '0;
            wr_gray_meta <= '0;
            wr_gray_rd   <= '0;
            out_valid    <= 1'b0;
        end else begin
            rd_ptr       <= rd_ptr_next;
            rd_gray      <= rd_gray_next;
            wr_gray_meta <= wr_gray;
            wr_gray_rd   <= wr_gray_meta;
            out_valid    <= (wr_gray_rd != rd_gray_next);
        end
    end

    ram_dual_clock #(.WIDTH(WIDTH), .DEPTH(DEPTH)) u_ram (
        .wr_clk (wr_clk),
        .wr_en  (push),
        .wr_addr(wr_ptr[AW-1:0]),
        .wr_data(in_data),
        .rd_clk (rd_clk),
        .rd_addr(rd_ptr_next[AW-1:0]),
        .rd_data(out_data)
    );

`ifdef FORMAL
    // Run by formal/fifo_async.sby inside formal/fifo_async_tb.sv, which makes
    // the two resets. The clocks are free inputs: the solver moves each of
    // them whenever it likes, so every ratio, phase and pause is covered.
    //
    // The registers start in their reset state, as they do in the FPGA.
    /* verilator lint_off MULTIDRIVEN */
    initial begin
        wr_ptr = '0; wr_gray = '0; rd_gray_meta = '0; rd_gray_wr = '0; rd_ptr_wr = '0;
        rd_ptr = '0; rd_gray = '0; wr_gray_meta = '0; wr_gray_rd = '0; out_valid = 1'b0;
    end

    // Everything either side knows, in binary and counted from the oldest of
    // it all (what the writer knows of the reader).
    wire [AW:0] f_r2 = from_gray(rd_gray_wr)   - rd_ptr_wr;
    wire [AW:0] f_r1 = from_gray(rd_gray_meta) - rd_ptr_wr;
    wire [AW:0] f_r  = rd_ptr                  - rd_ptr_wr;
    wire [AW:0] f_w2 = from_gray(wr_gray_rd)   - rd_ptr_wr;
    wire [AW:0] f_w1 = from_gray(wr_gray_meta) - rd_ptr_wr;
    wire [AW:0] f_w  = wr_ptr                  - rd_ptr_wr;

    // One storage slot, any, held for ever (see fifo_sync), and the word last
    // written to it.
    logic [AW-1:0]    f_slot;
    logic [WIDTH-1:0] f_data;
    always_ff @(posedge wr_clk) begin
        f_slot <= f_slot;
        if (push && wr_ptr[AW-1:0] == f_slot) f_data <= in_data;
    end
    wire [AW:0]   f_count    = wr_ptr - rd_ptr;             // words really inside
    wire [AW-1:0] f_offset   = f_slot - rd_ptr[AW-1:0];
    wire          f_occupied = ({1'b0, f_offset} < f_count);

    // Looked at after every step of either clock.
    always_comb begin
        // The order of what is known: each copy is behind the one it was taken
        // from, the reader is behind the writer, and all of it lies within
        // DEPTH. So the FIFO never holds more than DEPTH words, the writer
        // never has a word less room than it thinks, and the reader never
        // sees a word that is not there.
        assert (f_r2 <= f_r1);
        assert (f_r1 <= f_r);
        assert (f_r  <= f_w2);
        assert (f_w2 <= f_w1);
        assert (f_w1 <= f_w);
        assert (f_w  <= (AW + 1)'(DEPTH));
        assert (in_room <= (AW + 1)'(DEPTH) - f_count);

        assert (wr_gray == to_gray(wr_ptr));
        assert (rd_gray == to_gray(rd_ptr));

        // Never offers a word when empty; what it offers is what was written.
        if (out_valid) assert (f_r < f_w2);
        if (f_occupied) assert (u_ram.mem[f_slot] == f_data);
        if (out_valid && rd_ptr[AW-1:0] == f_slot) assert (out_data == f_data);

        // The RAM's rule: a word that will be offered is not the one being
        // written, should the two clocks tick together.
        if (push && wr_gray_rd != rd_gray_next) assert (wr_ptr[AW-1:0] != rd_ptr_next[AW-1:0]);
    end

    // How each side has moved since its last clock. These registers are reset
    // together with the FIFO, so they hold at any moment and not only at a
    // clock edge.
    logic [AW:0]      f_wr_gray_last, f_rd_gray_last;
    logic             f_held;       // a word was offered and not taken
    logic [WIDTH-1:0] f_held_data;
    logic             f_was_full;
    initial begin
        f_wr_gray_last = '0; f_rd_gray_last = '0; f_held = 1'b0; f_was_full = 1'b0;
    end

    always_ff @(posedge wr_clk or posedge wr_rst) begin
        if (wr_rst) begin
            f_wr_gray_last <= '0;
            f_was_full     <= 1'b0;
        end else begin
            f_wr_gray_last <= wr_gray;
            if (!in_ready) f_was_full <= 1'b1;
        end
    end

    always_ff @(posedge rd_clk or posedge rd_rst) begin
        if (rd_rst) begin
            f_rd_gray_last <= '0;
            f_held         <= 1'b0;
        end else begin
            f_rd_gray_last <= rd_gray;
            f_held         <= out_valid && !out_ready;
        end
    end
    always_ff @(posedge rd_clk) f_held_data <= out_data;

    wire [AW:0] f_wr_step = wr_gray ^ f_wr_gray_last;
    wire [AW:0] f_rd_step = rd_gray ^ f_rd_gray_last;

    always_comb begin
        // What makes the crossing safe: from one clock to the next, no more
        // than one bit of the pointer the other side looks at changes.
        assert ((f_wr_step & (f_wr_step - 1'b1)) == '0);
        assert ((f_rd_step & (f_rd_step - 1'b1)) == '0);

        // A word offered and not taken stays, unchanged.
        if (f_held) assert (out_valid);
        if (f_held && rd_ptr[AW-1:0] == f_slot) assert (out_data == f_held_data);

        // Filled, and then drained to empty.
        cover (f_was_full && !rd_rst && f_count == '0 && !out_valid);
    end
    /* verilator lint_on MULTIDRIVEN */
`endif
endmodule
