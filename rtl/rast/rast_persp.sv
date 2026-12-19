// The division for perspective: a pixel's place in the texture, u = S / Q
// and v = T / Q, for a new pixel in every clock.
//
// S, T and Q are what the rasteriser steps across a triangle: u/w, v/w and
// 1/w, which change evenly on the screen where u and v themselves do not
// (w is the distance from the eye). The result is 4096 * S / Q texels, in
// sixteenths of a texel, of which the lowest 12 bits come out: 8 bits of
// texel (the largest texture is 256 wide and repeats) and 4 of fraction.
// sim/models/raster_model.py has the same steps as `perspective`.
//
// Dividing is slow and multiplying is not, so there is one division, for
// 1 / Q, and two multiplications by it. And the division is kept small by
// first bringing Q to a fixed size:
//
//   clock 1       n: the number of zero bits above Q's first 1 (31 if Q
//                 has no 1 at all, or only the last)
//   clock 2       Q, S and T shifted left by n. Of Q that leaves a 1 and
//                 the 15 bits below it, the rest is dropped; of S and T
//                 the 18 bits from bit 32 down (they are signed, and
//                 their sign is bit 32).
//   clocks 3..18  r = 2**31 / (the 16 bits of Q), rtl/rast/rast_recip.sv:
//                 32768 .. 65536
//   clock 19      S's and T's 18 bits times r, one multiplier block each.
//                 Bits 27..16 of the products are u and v.
//
// Shifting Q and S by the same n changes nothing about S / Q, which is why
// that is free. It is also what a floating point number does: n is the
// exponent, the 16 bits are the mantissa. (n is roughly log2 of w, the
// distance: the number a later choice among smaller copies of the texture
// will want.)
//
// How good: exact when Q is a power of two (r is then 65536, everything
// else is shifts), which is so for every triangle without perspective, as
// the rasteriser then sets Q to 2**28. Otherwise up to a sixteenth of a
// texel too small, and one part in 32768 of the result off either way.
// The result must be below 4096 texels either way, or it wraps around.
module rast_persp (
    input  logic        clk,

    input  logic [31:0] s,        // signed
    input  logic [31:0] t,        // signed
    input  logic [31:0] q,        // not signed; 0 is taken as 1

    output logic [11:0] u,        // 19 clocks later: sixteenths of a texel
    output logic [11:0] v
);
    localparam int unsigned DIV = 16;   // clocks the reciprocal takes

    // The number of zero bits above the first 1: 31 if there is none.
    function automatic logic [4:0] leading_zeros(input logic [31:0] x);
        logic [4:0] n;
        n = 5'd31;
        for (int i = 1; i < 32; i++) if (x[i]) n = 5'(31 - i);
        return n;
    endfunction

    // A signed 32-bit number shifted left by n, bits 32..15 of it.
    /* verilator lint_off UNUSEDSIGNAL */
    function automatic logic signed [17:0] window(input logic [31:0] x, input logic [4:0] n);
        logic [63:0] shifted;
        shifted = {{32{x[31]}}, x} << n;
        return shifted[32:15];
    endfunction
    /* verilator lint_on UNUSEDSIGNAL */

    // Clock 1.
    logic [4:0]  n_1;
    logic [31:0] s_1, t_1, q_1;

    // Clock 2.
    /* verilator lint_off UNUSEDSIGNAL */
    wire  [31:0] q_shifted = q_1 << n_1;     // its top bit is 1, unless Q is 0: taken as 1 either way
    /* verilator lint_on UNUSEDSIGNAL */
    logic [14:0] mantissa_2;

    // S and T wait for the reciprocal: [k] is k clocks after clock 2.
    logic signed [17:0] sw [0:DIV];
    logic signed [17:0] tw [0:DIV];

    logic [16:0] r;

    rast_recip u_recip (
        .clk     (clk),
        .mantissa(mantissa_2),
        .r       (r)
    );

    // Clock 19.
    /* verilator lint_off UNUSEDSIGNAL */
    wire signed [35:0] su = sw[DIV] * $signed({1'b0, r});
    wire signed [35:0] tv = tw[DIV] * $signed({1'b0, r});
    /* verilator lint_on UNUSEDSIGNAL */

    always_ff @(posedge clk) begin
        n_1 <= leading_zeros(q);
        s_1 <= s;
        t_1 <= t;
        q_1 <= q;

        mantissa_2 <= q_shifted[30:16];
        sw[0]      <= window(s_1, n_1);
        tw[0]      <= window(t_1, n_1);
        for (int k = 1; k <= DIV; k++) begin
            sw[k] <= sw[k-1];
            tw[k] <= tw[k-1];
        end

        u <= su[27:16];
        v <= tv[27:16];
    end
endmodule
