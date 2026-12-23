// Simulation top for test_rast_persp_color.py: the two divisions of a pixel by
// its Q as the rasteriser has them (rtl/rast/rast_engine.sv): the texture
// coordinates', which finds n and the reciprocal, and the colour's, which
// uses them.
module tb_persp_color (
    input  logic             clk,
    input  logic [3:0]       on,
    input  logic [3:0][31:0] c,
    input  logic [31:0]      q,
    output logic [3:0][7:0]  color       // 22 clocks later
);
    logic [4:0]  zeros;
    logic [16:0] recip;

    /* verilator lint_off PINCONNECTEMPTY */
    rast_persp u_persp (
        .clk, .s(32'd0), .t(32'd0), .q, .base(16'd0), .fixed(1'b0), .last(4'd0), .up(1'b0),
        .u(), .v(), .level(), .frac(), .zeros, .recip
    );
    /* verilator lint_on PINCONNECTEMPTY */

    rast_persp_color u_color (.clk, .on, .c, .n(zeros), .r(recip), .color);
endmodule
