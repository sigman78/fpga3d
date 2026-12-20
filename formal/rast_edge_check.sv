// Properties of rtl/rast/rast_edge.sv, for formal/rast_edge.sby.
//
// What is assumed of the user is what the module's own promises say and no
// more (rtl/rast/rast_edge.sv, "what the user promises"; the simulation
// checks the same lines against the rasteriser): at a `go`, n and e are below
// d; no `go` or `load` while a step is in progress, and step, n and d stay
// as they are meanwhile. Between steps they may change: the rasteriser's
// second short edge takes over in the middle of a triangle.
//
// What is proved, for any step, n, d and starting values, and any sequence
// of loads and steps that keeps those promises:
//
//   1. After a step the remainder is below d again. (So with d as it was,
//      the next step may follow without a load.)
//   2. A step changes x and e such that
//          x_new = x_old + step + extra        (extra is 0 or 1)
//          extra * d + e_new = e_old + n
//      Together with 1 this is division with remainder: it has one solution,
//      and it says that x * d + e, the edge's position in units of 1/d
//      pixel, has grown by exactly step * d + n. No rounding, in any row.
//   3. Without a load or a step finishing, x and e do not change.
module rast_edge_check (
    input logic        clk,
    input logic        rst,
    input logic        load,
    input logic [15:0] x0,
    input logic [15:0] e0,
    input logic        go,
    input logic [15:0] step,
    input logic [15:0] n,
    input logic [15:0] d
);
    logic [15:0] x, e;
    logic        extra;

    rast_edge u_edge (.*);

    /* verilator lint_off PROCASSINIT */
    logic f_past = 1'b0;   // there is a clock before this one
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge clk) f_past <= 1'b1;

    // A step has just finished: x and e are new. The step was made with n
    // as it was at the `go`, d a clock later and `step` a clock after that,
    // and they were the same in all three clocks, so the clock before this
    // one has them all.
    logic [15:0] f_was_d;     // d in the clock before
    always_ff @(posedge clk) f_was_d <= d;

    logic        f_done;
    logic        f_had;       // there has been a step before this one,
    logic [15:0] f_had_d;     //   and this was its d

    always_ff @(posedge clk) begin
        f_done <= u_edge.go_2;
        if (rst) f_had <= 1'b0;
        else if (f_done) begin
            f_had   <= 1'b1;
            f_had_d <= f_was_d;
        end
    end

    always_ff @(posedge clk) begin
        if (!f_past) assume (rst);

        if (f_past && !rst && $past(!rst)) begin
            if (f_done) begin
                assert (e < $past(d));                                                              // 1
                assert (x == $past(x) + $past(step) + 16'(extra));                                  // 2
                assert ({1'b0, e} + (extra ? {1'b0, $past(d)} : 17'd0) == {1'b0, $past(e)} + {1'b0, $past(n)});
            end else if (!$past(load)) begin
                assert (x == $past(x) && e == $past(e));                                            // 3
            end

            cover (f_done && extra && $past(step) == 16'hFFFE);    // a step to the left that carries
            cover (f_done && !extra && $past(n) != 16'd0);
            cover (f_done && f_had && $past(d) != f_had_d);        // a step with another d than the step before
        end
    end
endmodule
