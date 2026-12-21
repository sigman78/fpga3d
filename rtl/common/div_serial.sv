// Division of two whole numbers that are not negative: quotient and
// remainder, one bit of the quotient a clock.
//
// Long division as on paper, in binary, where "how often does it fit" is
// only ever "once or not at all". Two registers side by side, `remainder`
// and `quotient`, start out holding the dividend. In every clock the pair
// moves one bit to the left: the remainder takes the dividend's next bit
// from the top of `quotient`, and if the divisor fits into what the
// remainder is now, it is taken off and a 1 comes into `quotient` at the
// bottom; else a 0. After QW clocks every bit of the dividend has moved up
// through the remainder, and `quotient` holds the QW bits that came in.
//
// The dividend has QW + DW bits and must be below divisor * 2**QW (so the
// divisor is not 0). That is what makes the quotient fit its QW bits, and
// it is the same as: the dividend's upper DW bits, where the remainder
// starts, are below the divisor. From there the remainder stays below the
// divisor: moved left with a bit added it is below twice the divisor, so
// it fits DW + 1 bits, and one taking off brings it back below.
//
//   clock      |  0    |  1 .. QW  |  QW + 1  |
//   start      | high  |           |          |
//   busy       |       |   high    |          |
//   done       |       |           |   high   |
//   quotient,  |       |           |  right, and stay
//   remainder  |       |           |  until the next `start`
//
// `start` while busy is not allowed. With a dividend that is too large, or
// after a `start` while busy, the module still takes QW clocks and says
// `done`; what it gives then is no quotient of anything.
//
// A shorter way, for a caller that knows its quotient is small (SKIP above
// 0, and `skip` with `start`). If the dividend's upper SKIP + DW bits are
// below the divisor, the first SKIP clocks would take nothing off: in each
// of them the remainder is an upper part of those bits, so below the
// divisor too, and the pair only moves one bit to the left. So the pair
// starts out moved SKIP bits to the left, and QW - SKIP clocks are left:
//
//   clock      |  0            |  1 .. QW - SKIP  |  QW - SKIP + 1  |
//   start,skip | high          |                  |                 |
//   busy       |               |      high        |                 |
//   done       |               |                  |      high       |
//
// The quotient and the remainder are the same as without `skip`: the
// quotient's upper SKIP bits are 0. `skip` without that promise kept gives
// no quotient of anything, as a dividend that is too large does.
module div_serial #(
    parameter int unsigned QW = 17,    // bits of the quotient
    parameter int unsigned DW = 16,    // bits of the divisor, and of the remainder
    parameter int unsigned SKIP = 0,   // clocks that a start with `skip` leaves out: below QW; 0: there is no such start

    localparam int unsigned CW = $clog2(QW + 1)
) (
    input  logic             clk,
    input  logic             rst,        // synchronous, active high

    input  logic             start,      // one clock: take the two numbers
    input  logic             skip,       // with `start`: the dividend is below divisor * 2**(QW - SKIP)
    input  logic [QW+DW-1:0] dividend,   // below divisor * 2**QW
    input  logic [DW-1:0]    divisor,

    output logic             busy,       // the QW clocks after `start` (QW - SKIP after one with `skip`)
    output logic             done,       // one clock: the first in which the result is there
    output logic [QW-1:0]    quotient,
    output logic [DW-1:0]    remainder
);
    logic [CW-1:0] left;                 // clocks of work still to do
    logic [DW-1:0] by;                   // the divisor

    // The remainder moved one bit to the left, with the dividend's next bit;
    // and that less the divisor, if the divisor fits (then it fits DW bits).
    wire  [DW:0]   moved = {remainder, quotient[QW-1]};
    logic          borrow;
    /* verilator lint_off UNUSEDSIGNAL */
    logic [DW:0]   less;
    /* verilator lint_on UNUSEDSIGNAL */
    assign {borrow, less} = {1'b0, moved} - {2'b00, by};
    wire           fits = !borrow;

    assign busy = left != '0;

    wire short = SKIP != 0 && skip;      // this start leaves the first SKIP clocks out

    always_ff @(posedge clk) begin
        done <= 1'b0;
        if (start) begin
            {remainder, quotient} <= short ? (QW + DW)'(dividend << SKIP) : dividend;
            by   <= divisor;
            left <= short ? CW'(QW - SKIP) : CW'(QW);
        end else if (busy) begin
            remainder <= fits ? less[DW-1:0] : moved[DW-1:0];
            quotient  <= QW'({quotient, fits});
            left      <= left - CW'(1);
            done      <= left == CW'(1);
        end
        if (rst) begin
            left <= '0;
            done <= 1'b0;
        end
    end

    // ---- what the user promises ------------------------------------------------------
    // Assumed in the proof, checked in simulation (rtl/common/promise.sv),
    // and not in the hardware.
    promise not_while_busy     (.clk, .rst, .kept(!(start && busy)));
    promise the_quotient_fits  (.clk, .rst, .kept(!start || dividend[QW+DW-1:QW] < divisor));
    promise it_fits_with_skip  (.clk, .rst, .kept(!(start && short) || (dividend >> (QW - SKIP)) < (QW + DW)'(divisor)));

`ifdef FORMAL
    // What is proved, for any widths: a result's remainder is below the
    // divisor, and the dividend is that remainder plus `f_taken`. And
    // f_taken is the divisor taken as often as the quotient says, built up
    // beside the quotient the way a product is built up on paper: doubled
    // in every clock, and the divisor added in the clocks in which the
    // quotient gets a 1.
    //
    // With F_MULTIPLY (small widths: a solver is slow at multiplying) also
    // that f_taken is the quotient's bits so far times the divisor, with a
    // real multiplication. Together: quotient * divisor + remainder is the
    // dividend, for every dividend and divisor that the widths allow.
    localparam int unsigned NW = QW + DW;

    /* verilator lint_off PROCASSINIT */
    logic f_past_valid = 1'b0;
    /* verilator lint_on PROCASSINIT */
    logic [NW-1:0] f_dividend;     // what the division in hand, or the last one, started from
    logic [NW-1:0] f_taken;
    logic          f_begun;        // there has been a `start` since the reset
    logic [CW:0]   f_clocks;       // clocks since that `start`, up to QW + 1
    logic [CW:0]   f_length;       // the clocks of work of that division: QW, or QW - SKIP
    logic          f_done_before;  // a division has finished since the reset
    logic          f_stepped;      // the clock before was one of work,
    logic          f_added;        // and in it the divisor was added to f_taken

    always_ff @(posedge clk) begin
        f_past_valid <= 1'b1;
        if (start) begin
            f_dividend <= dividend;
            f_taken    <= '0;
            f_begun    <= 1'b1;
            f_clocks   <= '0;
            f_length   <= short ? (CW + 1)'(QW - SKIP) : (CW + 1)'(QW);
        end else begin
            if (busy) f_taken <= (f_taken << 1) + NW'(fits ? by : '0);
            if (f_clocks != (CW + 1)'(QW + 1)) f_clocks <= f_clocks + (CW + 1)'(1);
        end
        if (done) f_done_before <= 1'b1;
        f_stepped <= busy && !start && !rst;
        f_added   <= fits;
        if (rst) begin
            f_begun       <= 1'b0;
            f_done_before <= 1'b0;
        end
    end

    // After `left` more clocks the pair will have moved `left` bits further:
    // what is in the remainder, and what has been taken off so far, stand
    // that many bits higher in the dividend than they do in the registers.
    // The upper `left` bits of `quotient` are the dividend's bits to come,
    // the bits below them the quotient's so far.
    wire [NW-1:0] f_to_come = NW'(quotient >> (CW'(QW) - left));
`ifdef F_MULTIPLY
    wire [QW-1:0] f_so_far  = quotient & ~({QW{1'b1}} << (CW'(QW) - left));
`endif

    always_ff @(posedge clk) begin
        if (!f_past_valid) assume (rst);

        if (f_past_valid && !rst) begin
            assert (left <= CW'(QW));
            if (!f_begun) assert (!busy && !done);
            if (f_begun) begin
                // When, by the clock: busy for QW clocks (QW - SKIP after a
                // start with `skip`), then `done` for one.
                assert (f_length == (CW + 1)'(QW) || (SKIP != 0 && f_length == (CW + 1)'(QW - SKIP)));
                assert (f_clocks <= (CW + 1)'(QW + 1));
                assert (busy == (f_clocks < f_length));
                assert (done == (f_clocks == f_length));
                if (busy) assert ((CW + 1)'(left) == f_length - f_clocks);

                // What: true in every clock of the division, and at its end
                // (left is 0 then) it is the result.
                assert (remainder < by);
                if (f_stepped) assert (quotient[0] == f_added);     // the quotient got its 1 where the divisor was added
                assert (f_dividend == ((f_taken + NW'(remainder)) << left) + f_to_come);
`ifdef F_MULTIPLY
                assert (f_taken == NW'(f_so_far) * NW'(by));
`endif
                if (!busy) begin
                    assert (f_dividend == f_taken + NW'(remainder));
`ifdef F_MULTIPLY
                    assert (f_dividend == NW'(quotient) * NW'(by) + NW'(remainder));
`endif
                end
            end

            // A division whose quotient is all ones and whose remainder is
            // the largest there is; one with quotient 0; a second division
            // that ends, and a third that starts in that same clock.
            // (Here, after the reset: in the first clock the registers
            // hold anything, and anything would do for these.)
            cover (f_begun && done && quotient == '1 && remainder == by - DW'(1) && by == '1);
            cover (f_begun && done && quotient == '0 && remainder != '0);
            cover (f_begun && done && f_done_before && start);
        end
    end

    // With SKIP: a short division whose quotient is the largest that fits
    // the bits that are left, with the largest remainder; and a long one
    // after a short one.
    if (SKIP != 0) begin : g_skip
        logic f_short_before;
        always_ff @(posedge clk) begin
            if (done && f_length != (CW + 1)'(QW)) f_short_before <= 1'b1;
            if (rst) f_short_before <= 1'b0;
            if (f_past_valid && !rst) begin
                cover (f_begun && done && f_length != (CW + 1)'(QW)
                       && quotient == QW'((QW'(1) << (QW - SKIP)) - QW'(1)) && remainder == by - DW'(1));
                cover (f_begun && done && f_length == (CW + 1)'(QW) && f_short_before && quotient[QW-1]);
            end
        end
    end
`endif
endmodule
