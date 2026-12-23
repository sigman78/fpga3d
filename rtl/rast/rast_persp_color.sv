// The division for perspective, a pixel's own colour: red, green, blue and
// alpha, for a new pixel in every clock. Each is either linear, a number that
// the rasteriser interpolates straight across the screen, or in perspective
// (docs/perspective-colour.md): C / Q, where C is what it interpolates, the
// colour times 1/w, and Q is 1/w. sim/models/raster_model.py has the same steps
// as `perspective_colour`.
//
// The expensive half of the division is not done here: rtl/rast/rast_persp.sv,
// which divides the texture coordinates of the same pixel by the same Q, has
// n, the zero bits above Q's first 1, and r, the reciprocal of what is left of
// Q. What is left to do for each part is what is done there for S and T, a
// shift and a product:
//
//   clock 1    C waits, while rast_persp finds n
//   clock 2    n into a register of the part's own; for a linear part 7
//   clock 3    C shifted left by n, and of that the 18 bits from bit 32 down
//   ..19       those wait for r, in a small memory (rtl/common/delay_line.sv);
//              in clock 19 r goes into a register of the part's own; for a
//              linear part 65536
//   clock 20   the product: its bits 35 to 16 are the colour in 256ths
//   clock 21   to the nearest whole number
//   clock 22   stopped at 0 and 255
//
// A linear part is a number of 8.16, the half for rounding already in it.
// Shifted by 7 and times 65536 its 18 bits come out as they went in: bits 25
// to 8 of C, and the whole part is the lowest 8 bits of what is above the
// 256ths. It is not rounded once more and not stopped, so it is bits 23 to 16
// of C whatever C is. So there is one way for both, and what is chosen is
// chosen well before it is used, in registers.
//
// u and v come out of rast_persp two clocks before the colour does here. The
// rasteriser has no use for the colour before that, and the two clocks are what
// the part's own registers for n and r cost. (n goes to 18 bits of shifter a
// part, and r to a multiplier block a part, which are not next to those of S and T.)
module rast_persp_color (
    input  logic             clk,

    input  logic [3:0]       on,       // the part is in perspective; does not change while pixels are inside
    input  logic [3:0][31:0] c,        // C, signed; or a linear part, 8.16
    input  logic [4:0]       n,        // rast_persp's, for the same pixel: a clock after `c`,
    input  logic [16:0]      r,        //   and 18 clocks after `c`: 32768 to 65536

    output logic [3:0][7:0]  color     // 22 clocks after `c`
);
    localparam int unsigned WAIT = 16;       // clocks from the shift to the product's numbers

    // `on`, in registers here: it comes from the register block.
    logic [3:0] on_q;

    always_ff @(posedge clk) on_q <= on;

    logic [3:0][31:0] c_1, c_2;
    logic [3:0][4:0]  n_2;
    logic [3:0][17:0] window_3, window_19;
    logic [3:0][16:0] r_19;

    delay_line #(.WIDTH(4 * 18), .DELAY(WAIT)) u_wait (.clk, .in(window_3), .out(window_19));

    for (genvar k = 0; k < 4; k++) begin : g_part
        /* verilator lint_off UNUSEDSIGNAL */
        wire [63:0]         shifted = {{32{c_2[k][31]}}, c_2[k]} << n_2[k];
        logic signed [35:0] product;
        /* verilator lint_on UNUSEDSIGNAL */
        logic signed [11:0] whole;

        always_ff @(posedge clk) begin
            c_1[k]      <= c[k];
            c_2[k]      <= c_1[k];
            n_2[k]      <= on_q[k] ? n : 5'd7;
            window_3[k] <= shifted[32:15];
            r_19[k]     <= on_q[k] ? r : 17'h10000;
            product     <= $signed(window_19[k]) * $signed({1'b0, r_19[k]});
            whole       <= $signed(product[35:24]) + 12'(on_q[k] && product[23]);
            if (on_q[k] && whole[11])           color[k] <= 8'd0;       // below 0
            else if (on_q[k] && |whole[10:8])   color[k] <= 8'd255;     // above 255
            else                                color[k] <= whole[7:0];
        end
    end
endmodule
