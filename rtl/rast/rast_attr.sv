// One interpolant, an attribute that changes evenly across a triangle
// (depth, red, green, blue): its value at the pixel the walk is at, fixed
// point with 16 fraction bits.
//
// Two registers. `at_row` is the value at the row's first pixel, the one at
// the long edge; from row to row it takes the gradient per row (`per_row`),
// and the gradient per pixel (`per_px`) as well when the edge took its extra
// pixel (the first pixel is then one further to the right). Those are two
// additions in two clocks of a row's preparation, `row_add` and then
// `row_next`: by the first it is not yet known whether the edge takes the
// extra pixel. `value` starts each row from `at_row` and takes `per_px` per
// pixel walked: added when walking to the right, subtracted to the left.
//
// All arithmetic wraps around at W bits, which does no harm as long as the
// true values fit: the lower bits of a sum do not depend on the upper ones.
// So an attribute of which only 8 whole bits are used needs W = 24 only.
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
    input  logic         row_add,    // on to the next row's first pixel: a row down,
    input  logic         row_next,   //   and then, a clock or more later,
    input  logic         extra,      //   one pixel further right if the edge took its extra one
    input  logic         advance,    // the walk moves one pixel

    output logic [W-1:0] value
);
    logic [W-1:0] at_row;

    always_ff @(posedge clk) begin
        if (row_begin)    value <= at_row;
        else if (advance) value <= dir ? value - per_px : value + per_px;

        if (row_add)                at_row <= at_row + per_row;
        else if (row_next && extra) at_row <= at_row + per_px;
        if (load)                   at_row <= start;
    end
endmodule
