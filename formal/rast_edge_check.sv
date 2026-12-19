// Properties of rtl/rast/rast_edge.sv, for formal/rast_edge.sby.
//
// What is proved, for any step, n and d with n < d, any starting values with
// e0 < d, and any sequence of loads and steps that follows the module's rule
// (wait for a step to finish):
//
//   1. The remainder stays below d, always.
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
    logic       f_past  = 1'b0;   // there is a clock before this one
    logic       f_valid = 1'b0;   // x and e have been loaded
    logic [1:0] f_busy  = 2'd0;   // clocks until the step in progress has finished
    /* verilator lint_on PROCASSINIT */

    wire f_stepping = (f_busy != 2'd0);

    always_ff @(posedge clk) begin
        f_past <= 1'b1;
        if (rst) begin
            f_valid <= 1'b0;
            f_busy  <= 2'd0;
        end else begin
            if (load) f_valid <= 1'b1;
            if (go) f_busy <= 2'd2;
            else if (f_stepping) f_busy <= f_busy - 2'd1;
        end
    end

    always_ff @(posedge clk) begin
        // The rules for whoever uses the module.
        assume (n < d);
        assume (!load || e0 < d);
        assume (!f_stepping || (!go && !load));   // wait for a step to finish
        assume (!go || f_valid);                  // load before the first step
        assume (!(go && load));
        if (f_past) assume ($stable(step) && $stable(n) && $stable(d));
        if (!f_past) assume (rst);

        if (f_valid && !rst) assert (e < d);                                      // 1

        if (f_past && !rst && $past(!rst) && $past(f_valid)) begin
            if ($past(f_busy) == 2'd1) begin                                      // 2: a step has just finished
                assert (x == $past(x) + step + 16'(extra));
                assert ({1'b0, e} + (extra ? {1'b0, d} : 17'd0) == {1'b0, $past(e)} + {1'b0, n});
            end else if (!$past(load)) begin                                      // 3
                assert (x == $past(x) && e == $past(e));
            end

            cover ($past(f_busy) == 2'd1 && extra && step == 16'hFFFE);   // a step to the left that carries
            cover ($past(f_busy) == 2'd1 && !extra && n != 16'd0);
        end
    end
endmodule
