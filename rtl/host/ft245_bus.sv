// The FT232H's bus in synchronous FIFO mode ("245"): the state machine on the
// pins, all of it on the FT232H's own 60 MHz clock. The FIFOs to the system
// clock are around it (rtl/host/ft245_sync.sv); docs/ft232h-link.md has the
// bus, the wiring and the timing.
//
// The rules of the bus, at every rising edge of ft_clk:
//   - RD# low and RXF# low: a byte from the PC is taken.
//   - WR# low and TXE# low: a byte for the PC is given.
//   - The FT232H drives the data pins while OE# is low. OE# must be low for a
//     clock before RD# is.
//   - One direction at a time.
//
// Every pin has a register in its pin cell, in both directions: from the
// FT232H's clock edge to its outputs being there takes up to 9 ns of the
// 16.7, and it wants its inputs 7.5 ns before the next edge, which leaves no
// time for logic. The price is that the state machine sees the bus a clock
// late and acts on it a clock later still:
//
//   Reading. A byte is taken by what the pins were at the edge, not by what
//   the state machine wants: take_valid is "RD# was low at that edge, and so
//   was RXF#". After it has seen a reason to stop, bytes keep coming for a
//   few clocks, and they have to go somewhere: hence `room` and ROOM_STOP.
//   One byte in READ_CLOCKS clocks while it lasts: RD# is low in one clock of
//   that many. At 1 the FT232H's outputs change in every clock, and that is
//   too much for the breakout on this board: while it also sends to the PC,
//   the FT232H drops off the USB within a second if most of the data lines
//   change at once (docs/hist/2026-12-28-ft245-link-on-the-board.md).
//
//   Writing. Whether a byte was taken is known only in the clock after the
//   edge. If WR# stayed low, the next byte would be on the pins by then, and
//   if TXE# was high at the first edge and low at the second, the second byte
//   would overtake the first; giving the first again could not mend that. So
//   WR# is low in every other clock, and in between the answer is looked at:
//   one byte in two clocks, 30 MB/s. (To have one a clock, TXE# would have to
//   hold the output registers directly from its pin.) A byte that was not
//   taken stays in the output register and is given again later, also after a
//   read in between.
//
// Turning the bus round: the side that drove lets go, then a whole clock in
// which nobody drives, then the other. ft_data_oe is an ordinary register
// (the pin cell has no place for it), so it goes high a clock before WR# goes
// low, and low two clocks before OE# does.
//
// Fairness: with work in both directions they take turns, and a direction
// gives way after BURST_CLOCKS.
module ft245_bus #(
    parameter int unsigned ROOM_BITS    = 12,   // width of `room`
    parameter int unsigned ROOM_START   = 512,  // free places for a read to begin
    parameter int unsigned BURST_CLOCKS = 256,  // power of two
    parameter int unsigned READ_CLOCKS  = 1     // clocks to a byte from the PC; power of two
) (
    input  logic       ft_clk,
    input  logic       ft_rst,      // synchronous, active high

    // pins
    input  logic [7:0] ft_data_in,
    output logic [7:0] ft_data_out,
    output logic       ft_data_oe,  // 1: the FPGA drives the data pins
    input  logic       ft_rxf_n,
    input  logic       ft_txe_n,
    output logic       ft_rd_n,
    output logic       ft_wr_n,
    output logic       ft_oe_n,

    // bytes from the PC. They cannot be refused: `room` is how many more fit,
    // and it may be late in going up but not in going down.
    output logic [7:0]           take_data,
    output logic                 take_valid,
    input  logic [ROOM_BITS-1:0] room,

    // bytes for the PC
    input  logic [7:0] give_data,
    input  logic       give_valid,
    output logic       give_ready
);
    // A read ends when fewer places than this are free. Up to 3 bytes are
    // still to come when it does: `room` is a register ago, the decision
    // another, and the byte at the edge at which RD# goes high counts too.
    localparam int unsigned ROOM_STOP = 4;

    localparam int unsigned BW = $clog2(BURST_CLOCKS);
    localparam int unsigned SW = (READ_CLOCKS > 1) ? $clog2(READ_CLOCKS) : 1;

    if (ROOM_START < ROOM_STOP || BURST_CLOCKS != (1 << BW) || READ_CLOCKS != (1 << $clog2(READ_CLOCKS))) begin : g_check
        $error("ft245_bus: ROOM_START must be at least 4, BURST_CLOCKS and READ_CLOCKS powers of two");
    end

    typedef enum logic [2:0] {
        S_IDLE,      // nobody drives the data pins
        S_TURN,      // OE# low, RD# still high
        S_READ,      // OE# low, RD# low in one clock of READ_CLOCKS, the first one too
        S_READ_END,  // RD# high, OE# still low
        S_GAP,       // everything high, nobody drives: the last driver lets go
        S_DRIVE,     // our byte on the data pins, WR# still high
        S_STROBE,    // WR# low: the byte is given at the end of this clock, if TXE# is low
        S_RESULT     // WR# high: was it?
    } state_t;

    state_t        state, state_next;
    logic          pending;      // the byte in ft_data_out has not been given yet
    logic          load;         // take the next byte into ft_data_out
    logic          last_read;    // the last burst was a read
    logic          was_reading;  // RD# was low at the last edge
    logic          room_start, room_stop;
    logic [BW:0]   burst;        // clocks in this burst; the top bit stays set
    logic [SW-1:0] slot;         // of the next clock, if it is a reading one: RD# is low in slot 0

    // ---- registers in the pin cells ------------------------------------------
    // They start high (idle), also before the clock runs.
    /* verilator lint_off PROCASSINIT */
    (* syn_useioff, ioff_dir = "input"  *) logic       rxf_n_q = 1'b1;
    (* syn_useioff, ioff_dir = "input"  *) logic       txe_n_q = 1'b1;
    (* syn_useioff, ioff_dir = "input"  *) logic [7:0] data_q;
    (* syn_useioff, ioff_dir = "output" *) logic       rd_n_pad = 1'b1;
    (* syn_useioff, ioff_dir = "output" *) logic       wr_n_pad = 1'b1;
    (* syn_useioff, ioff_dir = "output" *) logic       oe_n_pad = 1'b1;
    (* syn_useioff, ioff_dir = "output" *) logic [7:0] data_pad;
    logic                                              data_oe = 1'b0;
    /* verilator lint_on PROCASSINIT */

    always_ff @(posedge ft_clk) begin
        rxf_n_q  <= ft_rxf_n;
        txe_n_q  <= ft_txe_n;
        data_q   <= ft_data_in;
        rd_n_pad <= !(state_next == S_READ && slot == '0);
        wr_n_pad <= !(state_next == S_STROBE);
        oe_n_pad <= !(state_next == S_TURN || state_next == S_READ || state_next == S_READ_END);
        data_oe  <= (state_next == S_DRIVE || state_next == S_STROBE || state_next == S_RESULT);
        if (load) data_pad <= give_data;
    end

    assign ft_rd_n     = rd_n_pad;
    assign ft_wr_n     = wr_n_pad;
    assign ft_oe_n     = oe_n_pad;
    assign ft_data_out = data_pad;
    assign ft_data_oe  = data_oe;

    // ---- bytes taken -----------------------------------------------------------
    assign take_data  = data_q;
    assign take_valid = was_reading && !rxf_n_q;

    // ---- what to do next -------------------------------------------------------
    wire can_read  = !rxf_n_q && room_start;
    wire can_write = !txe_n_q && (pending || give_valid);
    wire given     = (state == S_RESULT) && !txe_n_q;
    wire long      = burst[BW];

    assign give_ready = load;

    // RD# as it is now, for the logic: rd_n_pad's only way out is its pin.
    wire rd_low = (state == S_READ) && (slot == SW'(1 % READ_CLOCKS));

    always_comb begin
        state_next = state;
        load       = 1'b0;
        unique case (state)
            S_IDLE:
                if (can_read && !(can_write && last_read)) begin
                    state_next = S_TURN;
                end else if (can_write) begin
                    state_next = S_DRIVE;
                    load       = !pending;
                end
            S_TURN:     state_next = S_READ;
            S_READ:     if (rxf_n_q || room_stop || (long && can_write)) state_next = S_READ_END;
            S_READ_END: state_next = S_GAP;
            S_GAP:      state_next = S_IDLE;
            S_DRIVE:    state_next = S_STROBE;
            S_STROBE:   state_next = S_RESULT;
            S_RESULT:
                if (given && give_valid && !(long && can_read)) begin
                    state_next = S_STROBE;
                    load       = 1'b1;
                end else begin
                    state_next = S_GAP;
                end
        endcase
        if (ft_rst) begin
            state_next = S_IDLE;
            load       = 1'b0;
        end
    end

    always_ff @(posedge ft_clk) begin
        state       <= state_next;
        was_reading <= rd_low;
        slot        <= (state_next == S_READ && slot != SW'(READ_CLOCKS - 1)) ? slot + 1'b1 : '0;
        room_start  <= (room >= ROOM_BITS'(ROOM_START));
        room_stop   <= (room <  ROOM_BITS'(ROOM_STOP));

        if (ft_rst)     pending <= 1'b0;
        else if (load)  pending <= 1'b1;
        else if (given) pending <= 1'b0;

        if (state == S_TURN)  last_read <= 1'b1;
        if (state == S_DRIVE) last_read <= 1'b0;

        if (state == S_IDLE) burst <= '0;
        else if (!long)      burst <= burst + 1'b1;

        if (ft_rst) begin
            last_read   <= 1'b0;
            was_reading <= 1'b0;
            room_start  <= 1'b0;
        end
    end

`ifdef FORMAL
    // The FT232H is free: RXF#, TXE# and the data do as they like in every
    // clock. The FIFO for the bytes taken is a counter of `f_used` places out
    // of F_DEPTH, emptied whenever the solver likes.
    localparam int unsigned F_DEPTH = 12;

    /* verilator lint_off PROCASSINIT */
    logic f_past_valid = 1'b0;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge ft_clk) f_past_valid <= 1'b1;
    always_comb if (!f_past_valid) assume (ft_rst);

    /* verilator lint_off UNDRIVEN */
    (* anyseq *) logic    f_drain;   // the solver's to choose, in every clock
    /* verilator lint_on UNDRIVEN */
    logic [ROOM_BITS-1:0] f_used;
    always_ff @(posedge ft_clk) begin
        if (ft_rst) f_used <= '0;
        else        f_used <= f_used + ROOM_BITS'(take_valid) - ROOM_BITS'(f_drain && f_used != '0);
    end
    always_comb assume (room == ROOM_BITS'(F_DEPTH) - f_used);

    // The pins as they were at the last edge, and the byte taken there.
    logic       f_rd_n, f_wr_n, f_oe_n, f_oe, f_rxf_n, f_txe_n;
    logic [7:0] f_in;
    always_ff @(posedge ft_clk) begin
        f_rd_n <= ft_rd_n;  f_wr_n  <= ft_wr_n;   f_oe_n  <= ft_oe_n;  f_oe <= ft_data_oe;
        f_in   <= ft_data_in;
        f_rxf_n <= ft_rxf_n;  f_txe_n <= ft_txe_n;
    end

    // How long ago RD# was last low, in clocks, by the pins alone: READ_CLOCKS
    // at most, and that too if it has not been since OE# went low.
    int unsigned f_since;
    logic        f_first;    // it has not been
    always_ff @(posedge ft_clk) begin
        if (ft_oe_n)                    f_since <= READ_CLOCKS;
        else if (!ft_rd_n)              f_since <= 1;
        else if (f_since < READ_CLOCKS) f_since <= f_since + 1;
        f_first <= ft_oe_n || (f_first && ft_rd_n);
    end

    // Bytes accepted from the give side but not yet taken by the FT232H, by
    // the pins alone: at most one, and it is f_byte.
    logic       f_owed;
    logic [7:0] f_byte;
    wire        f_given = !ft_wr_n && !ft_txe_n;   // at the coming edge
    always_ff @(posedge ft_clk) begin
        if (ft_rst) f_owed <= 1'b0;
        else        f_owed <= (f_owed && !f_given) || (give_valid && give_ready);
        if (give_valid && give_ready) f_byte <= give_data;
    end

    always_ff @(posedge ft_clk) begin
        if (f_past_valid && !ft_rst && !$past(ft_rst)) begin
            // Every byte the bus moved to us is passed on, in the clock after,
            // and nothing else is.
            assert (take_valid == (!f_rd_n && !f_rxf_n));
            if (take_valid) assert (take_data == f_in);
            // There is always a place for it.
            assert (f_used <= ROOM_BITS'(F_DEPTH));
            if (take_valid) assert (f_used < ROOM_BITS'(F_DEPTH));

            // RD# only with OE# low, and low in the clock before too.
            if (!ft_rd_n) assert (!ft_oe_n && !f_oe_n);
            // Nobody else drives while OE# is low, nor in the clock before it
            // goes low or the clock after it has gone high.
            if (!ft_oe_n) assert (!ft_data_oe && !f_oe);
            if (ft_data_oe) assert (f_oe_n);
            // WR# only with our byte on the pins, and the drivers on in the
            // clock before too. One clock at a time.
            if (!ft_wr_n) assert (ft_data_oe && f_oe && f_wr_n && ft_oe_n && ft_rd_n);

            // What is on the pins at a strobe is the one byte still owed, so
            // each byte is given once, in order, however often TXE# refuses.
            if (!ft_wr_n) assert (f_owed && ft_data_out == f_byte);
            if (give_valid && give_ready) assert (!f_owed || (state == S_RESULT && !f_txe_n));

            // Ties the state machine to the pins (for the induction).
            assert (ft_rd_n == !rd_low);
            if (state != S_READ || READ_CLOCKS == 1) assert (slot == '0);
            assert (ft_wr_n == !(state == S_STROBE));
            assert (ft_oe_n == !(state == S_TURN || state == S_READ || state == S_READ_END));
            assert (ft_data_oe == (state == S_DRIVE || state == S_STROBE || state == S_RESULT));
            assert (was_reading == !f_rd_n);
            assert (rxf_n_q == f_rxf_n && txe_n_q == f_txe_n && data_q == f_in);
            assert (f_owed == (pending && !(state == S_RESULT && !f_txe_n)));
            if (state == S_DRIVE || state == S_STROBE || state == S_RESULT) assert (pending);
            if (pending) assert (ft_data_out == f_byte);
            if (state == S_RESULT) assert (!f_wr_n);
            // Within a read RD# is low every READ_CLOCKS clocks and no oftener.
            if (!ft_rd_n) assert (f_since == READ_CLOCKS);
            if (state == S_READ && ft_rd_n && !f_first) assert (f_since == ((slot == '0) ? READ_CLOCKS - 1 : 32'(slot) - 1));
            if (state == S_READ) assert (!f_first || !ft_rd_n);
            if (was_reading) assert (state == S_READ || state == S_READ_END);

            // A burst in one direction ends if the other has work.
            cover ($past(state) == S_READ && state == S_READ_END && $past(burst[BW]) && !$past(rxf_n_q));
        end
        // Read, write, a refused byte given again after a read.
        cover (f_past_valid && !ft_rst && state == S_DRIVE && pending && last_read && $past(state) == S_IDLE && f_used != '0);
        // (At one clock a byte another one still arrives then; slower, none can.)
        cover (f_past_valid && !ft_rst && state == S_READ_END && $past(room_stop) && (take_valid || READ_CLOCKS > 1));
        cover (f_past_valid && !ft_rst && state == S_STROBE && $past(state) == S_RESULT);
    end
`endif
endmodule
