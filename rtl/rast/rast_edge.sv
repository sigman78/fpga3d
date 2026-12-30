// One edge of a trapezoid: where it is in the current row, and the step to
// the next row.
//
// The edge's position is a whole pixel `x` and a remainder `e`, which counts
// in units of 1/d of a pixel. From one row to the next the edge moves by
// step + n/d pixels: x takes `step`, e takes `n`, and when e reaches d it
// gives one pixel to x and loses d. Nothing is ever rounded, so after any
// number of rows x is exactly where the true edge puts it. (Edge setup works
// out step, n, d and the starting values: rast_edge_setup.sv.)
//
// `load` takes the starting values. `go` starts a step: the additions are
// spread over three clocks, each short enough for a fast clock, and x and e
// change at the third clock edge after `go`. `extra` says whether this step
// gave x its extra pixel; it is valid in the clock before x changes and stays
// until the next step. After `go`, wait for the step to finish before the
// next `go` or `load`, and leave step, n and d as they are meanwhile. At a
// `go`, n and e must be below d (e is, after a step; so this is about what
// is loaded, and about a d that changes between steps). That last rule is
// what makes the step exact, and it is edge setup's to keep, which works the
// numbers out; with any others the module still does what the model says
// (sim/models/raster_model.py), only that is no edge of a triangle then.
//
//   clock      |  1    |  2    |  3    |  4
//   go         | high  |       |       |
//   sum        |       | e + n |       |
//   over, extra|       |       | valid | valid ...
//   x, e       | old   | old   | old   | new
module rast_edge (
    input  logic        clk,
    input  logic        rst,     // synchronous, active high

    input  logic        load,
    input  logic [15:0] x0,
    input  logic [15:0] e0,

    input  logic        go,
    input  logic [15:0] step,    // whole pixels per row; negative as two's complement
    input  logic [15:0] n,       // plus n/d of a pixel per row
    input  logic [15:0] d,

    output logic [15:0] x,
    output logic [15:0] e,
    output logic        extra
);
    logic        go_1, go_2;   // `go`, one and two clocks later
    logic [16:0] sum;          // e + n
    /* verilator lint_off UNUSEDSIGNAL */
    logic [16:0] over;         // sum - d, if that is not negative (then it fits 16 bits)
    /* verilator lint_on UNUSEDSIGNAL */
    logic        borrow;       // it is negative: sum < d

    assign extra = !borrow;

    always_ff @(posedge clk) begin
        go_1 <= go && !rst;
        go_2 <= go_1 && !rst;

        if (go)   sum <= {1'b0, e} + {1'b0, n};
        if (go_1) {borrow, over} <= {1'b0, sum} - {2'b00, d};
        if (go_2) begin
            e <= extra ? over[15:0] : sum[15:0];
            x <= x + step + 16'(extra);
        end

        if (load) begin
            x <= x0;
            e <= e0;
        end
    end

    // ---- what the user promises ------------------------------------------------------
    // Assumed in the proof (formal/rast_edge_check.sv), checked in simulation
    // (rtl/common/promise.sv), and not in the hardware.
    wire         f_stepping = go_1 || go_2;     // the two clocks after a `go`
    logic [47:0] f_was;                         // step, n and d in the clock before
    always_ff @(posedge clk) f_was <= {step, n, d};

    promise not_go_with_load     (.clk, .rst, .kept(!(go && load)));
    promise wait_for_the_step    (.clk, .rst, .kept(!(f_stepping && (go || load))));
    promise below_d_at_go        (.clk, .rst, .kept(!go || (n < d && e < d)));
    promise same_during_the_step (.clk, .rst, .kept(!f_stepping || {step, n, d} == f_was));
endmodule
