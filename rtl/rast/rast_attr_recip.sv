// The reciprocal of a triangle's area, for attribute setup
// (rtl/rast/rast_attr_setup.sv), which divides by the area three times for
// every attribute and does it by multiplying with this.
//
// What comes out is defined by `attr_reciprocal` in
// sim/models/raster_model.py; docs/attribute-reciprocal.md says why it is
// these numbers:
//
//   shift    how far the area is moved left for its bit 31 to be set: 0 to 31
//   inverse  2**65 - 1 divided by the moved area, rounded down: 34 bits,
//            the top one set
//
// So a number times `inverse`, moved right by 65 - shift, is that number
// divided by the area, as nearly as 34 bits say it (too small by less than
// one part in 2**33).
//
// 2**65 - 1 and not 2**65: for an area that is a power of two, 2**65 by the
// moved area is 2**34, one bit too many. For every other area the two give
// the same.
//
// How. The area is moved left one place a clock until its top bit is set,
// and then the divider (rtl/common/div_serial.sv) makes the 34 bits, one a
// clock. 1 to 32 clocks for the first, 36 for the second: `ready` is 38 to
// 69 clocks after `go`. Edge setup, which knows the area early, works on
// for longer than that.
module rast_attr_recip (
    input  logic        clk,
    input  logic        rst,       // synchronous, active high

    input  logic        go,        // one clock: take the area
    input  logic [31:0] area,      // above 0

    output logic        ready,     // from the clock the two below are right, to the next `go`
    output logic [33:0] inverse,
    output logic [4:0]  shift
);
    typedef enum logic [1:0] {S_IDLE, S_MOVE, S_DIVIDE, S_WAIT} state_t;

    state_t      state;
    logic [31:0] moved;            // the area, moved left `shift` places

    logic        div_done;
    /* verilator lint_off UNUSEDSIGNAL */
    logic        div_busy;
    logic [31:0] div_r;
    /* verilator lint_on UNUSEDSIGNAL */

    // The quotient stays in the divider until its next start: it is `inverse`.
    div_serial #(.QW(34), .DW(32)) u_div (
        .clk,
        .rst,
        .start    (state == S_DIVIDE),
        .skip     (1'b0),
        .dividend ({1'b0, {65{1'b1}}}),
        .divisor  (moved),
        .busy     (div_busy),
        .done     (div_done),
        .quotient (inverse),
        .remainder(div_r)
    );

    always_ff @(posedge clk) begin
        unique case (state)
            S_MOVE: if (moved[31]) state <= S_DIVIDE;
                    else begin
                        moved <= moved << 1;
                        shift <= shift + 5'd1;
                    end
            S_DIVIDE: state <= S_WAIT;
            S_WAIT: if (div_done) begin
                ready <= 1'b1;
                state <= S_IDLE;
            end
            default: ;
        endcase

        if (go) begin
            moved <= area;
            shift <= 5'd0;
            ready <= 1'b0;
            state <= S_MOVE;
        end
        if (rst) begin
            state <= S_IDLE;
            ready <= 1'b0;
        end
    end

    // ---- what the user promises ------------------------------------------------------
    // Assumed in a proof, checked in simulation (rtl/common/promise.sv), and
    // not in the hardware.
    promise not_go_while_working (.clk, .rst, .kept(!(go && state != S_IDLE)));
    promise an_area_above_0      (.clk, .rst, .kept(!go || area != 32'd0));
endmodule
