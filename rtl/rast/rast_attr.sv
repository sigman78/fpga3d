// One value that changes evenly across a triangle (depth, red, green, blue):
// its value at the pixel the walk is at, fixed point with 16 fraction bits.
//
// Two registers. `at_row` is the value at the row's first pixel, the one at
// the long edge; from row to row it takes `per_row`, and `per_px` as well
// when the edge took its extra pixel (the first pixel is then one further to
// the right). `value` starts each row from `at_row` and takes `per_px` per
// pixel walked: added when walking to the right, subtracted to the left.
//
// All arithmetic wraps around at W bits, which does no harm as long as the
// true values fit: the lower bits of a sum do not depend on the upper ones.
// So a value of which only 8 whole bits are used needs W = 24 only.
//
// The parameters must be there a clock before they are first used.
module rast_attr #(
    parameter int unsigned W = 32
) (
    input  logic         clk,

    input  logic         load,       // take `start` for the first row
    input  logic [W-1:0] start,
    input  logic [W-1:0] per_row,
    input  logic [W-1:0] per_px,
    input  logic         dir,        // the walk goes to the left

    input  logic         row_begin,  // `value` becomes the row's first pixel's
    input  logic         row_next,   // on to the next row's first pixel,
    input  logic         extra,      //   one pixel further right than the edge's whole step
    input  logic         advance,    // the walk moves one pixel

    output logic [W-1:0] value
);
    logic [W-1:0] at_row;
    logic [W-1:0] row_more;    // per row, with the extra pixel
    logic [W-1:0] walk_step;   // per pixel walked

    always_ff @(posedge clk) begin
        row_more  <= per_row + per_px;
        walk_step <= dir ? -per_px : per_px;

        if (row_begin)    value <= at_row;
        else if (advance) value <= value + walk_step;

        if (row_next) at_row <= at_row + (extra ? row_more : per_row);
        if (load)     at_row <= start;
    end
endmodule
