// How much fog a pixel gets, from its depth.
//
// The PC says how much fog there is at 64 depths, evenly spaced: entry i of
// a table is the amount at depth i * 1024, 0 (none) to 255 (nothing but
// fog). A depth between two of them gets an amount between theirs, as far
// along as it is between the two depths (its bits 9..2 say that, in 256ths);
// after the last entry the amount stays the last entry's.
//
// What comes out is a weight, 0 to 256: how far the pixel's colour goes
// towards the fog's. 256 is "all the way", which an amount of 255 becomes,
// so that the thickest fog is the fog's colour exactly. With it comes what is left
// of the 256 for the pixel's own colour.
//
// A pipeline: a depth in every clock, its weight five clocks later.
//
//   1   the table's two entries around the depth
//   2   the lower one, and the difference to the upper one
//   3   the difference's share
//   4   the amount: the lower one plus that
//   5   the weight, and 256 less the weight
//
// sim/models/raster_model.py, fog_weight, is the same sum.
//
// The table is written one entry at a time, while no pixel is on its way
// (the registers see to that). It is a memory and has no reset: it keeps
// what was written until it is written again.
module rast_fog (
    input  logic        clk,

    input  logic        we,        // write an entry of the table
    input  logic [5:0]  at,
    input  logic [7:0]  value,

    input  logic        on,        // fog is on; if not, the weight is 0. Does not change while pixels are on their way
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [15:0] depth,     // (its lowest two bits make no difference)
    /* verilator lint_on UNUSEDSIGNAL */
    output logic [8:0]  weight,    // five clocks later: 0 .. 256,
    output logic [8:0]  rest       //   and 256 - weight
);
    logic [7:0] table_ [64];

    wire [5:0] here  = depth[15:10];
    wire [5:0] after = (here == 6'd63) ? 6'd63 : here + 6'd1;

    logic [7:0]        lower_1, upper_1;
    logic [7:0]        share_1, share_2;    // how far the depth is from the lower entry to the upper, in 256ths
    logic [7:0]        lower_2;
    logic signed [8:0] step_2;              // upper - lower
    logic [7:0]        lower_3;
    logic [7:0]        amount_4;

    // step * share is at most 255 * 255 either way: 17 bits with the sign.
    /* verilator lint_off UNUSEDSIGNAL */
    logic signed [17:0] part_3;
    wire signed [10:0] sum_4 = $signed({3'b000, lower_3}) + 11'(part_3 >>> 8);   // between the two entries: 0 .. 255
    /* verilator lint_on UNUSEDSIGNAL */

    always_ff @(posedge clk) begin
        if (we) table_[at] <= value;

        lower_1 <= table_[here];
        upper_1 <= table_[after];
        share_1 <= depth[9:2];

        lower_2 <= lower_1;
        step_2  <= $signed({1'b0, upper_1}) - $signed({1'b0, lower_1});
        share_2 <= share_1;

        lower_3 <= lower_2;
        part_3  <= step_2 * $signed({1'b0, share_2});

        amount_4 <= sum_4[7:0];

        weight <= on ? {1'b0, amount_4}  + {8'd0, amount_4[7]}  : 9'd0;
        rest   <= on ? {1'b0, ~amount_4} + {8'd0, ~amount_4[7]} : 9'd256;     // (255 - amount is its bits turned over)
    end
endmodule
