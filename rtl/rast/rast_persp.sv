// The division for perspective: a pixel's texture coordinates, u = S / Q
// and v = T / Q, for a new pixel in every clock; and which of the texture's
// mip levels the pixel is drawn from.
//
// S, T and Q are what the rasteriser interpolates across a triangle: u/w,
// v/w and 1/w, which change evenly on the screen where u and v themselves
// do not (w is the distance from the eye). The result is 4096 * S / Q
// texels, in sixteenths of a texel, as a signed number of 20 bits: 4 bits
// of fraction, 8 of texel (the largest texture is 256 wide), and 8 more
// above those. A texture that repeats needs the lowest 12 only; one whose
// coordinates are clamped needs the rest, to know that a pixel is beyond
// its edge and on which side.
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
//                 their sign is bit 32) and, apart from those, the 4 below them.
//   clocks 3..18  r = 2**31 / (the 16 bits of Q), rtl/rast/rast_recip.sv:
//                 32768 .. 65536
//   clock 19      S's and T's 18 bits times r, one multiplier block each; and
//                 the 4 bits times r's upper 8, in LUTs, plus 6 unless r is 65536
//   clock 20      the two added up, in 32nds of a sixteenth, and what is below
//                 a sixteenth dropped: u and v. Shifted right by the level (below): from here on
//                 they count in texels of that level
//
// Shifting Q and S by the same n changes nothing about S / Q, which is why
// that is free. It is also what a floating point number does: n is the
// exponent, the 16 bits are the mantissa.
//
// The level (LOD). A texture drawn small is drawn from one of its MIP
// levels (level 1 is half as wide, level 2 a quarter), the one whose texels
// are about a pixel large on the screen. How many texels a pixel covers
// goes with 1 / Q**2 across a triangle, so the level is minus twice the
// log2 of Q, plus a number for the whole triangle
// (`base`, the triangle LOD). And log2 of Q is nearly there: n is its whole
// part (31 - n is), and the mantissa's bits below the first are close to
// its fraction. In sixteenths of a level, while the reciprocal is being
// divided out:
//
//   clock 3       32 * n less the 5 bits below the mantissa's first; 0 with
//                 `fixed`: then `base` is the pixel's LOD whatever Q is
//   clock 4       plus `base`
//   clock 5       the whole levels of that, but at least 0 and at most `last`
//
// For a pixel with trilinear filtering, which takes two levels, its own and
// the next, the rasteriser sends it through here twice, the second time
// with `up`: that gives the level after its own. Both times `frac` is how
// far the pixel is from its own level towards the next, the sixteenths that
// the whole levels leave over; 0 where there is no next level (at the last
// one, and below level 0), and then `up` changes nothing.
//
// How good: exact when Q is a power of two (r is then 65536, everything
// else is shifts), which is so for every triangle without perspective, as
// the rasteriser then sets Q to 2**28. Otherwise the sum is a little too small
// before its lowest bits are dropped, and one part in 32768 of the result off
// either way. That is what the 6 are for: a place that is a whole number
// of sixteenths, as with a pixel a texel, would else become the one below it (and
// did, with the 18 bits alone, on nearly every pixel). It stays what it is up to
// about 256 texels from 0, and nearly always up to 512.
// The result must be below 4096 texels either way, or it wraps around.
//
// A pixel's colour in perspective is divided by the same Q, in
// rtl/rast/rast_persp_color.sv, which is given n and r.
module rast_persp (
    input  logic        clk,

    input  logic [31:0] s,        // signed
    input  logic [31:0] t,        // signed
    input  logic [31:0] q,        // not signed; 0 is taken as 1
    input  logic [15:0] base,     // the triangle LOD: signed, sixteenths of a level, the LOD where Q is 2**31
    input  logic        fixed,    // `base` is the LOD at every Q
    input  logic [3:0]  last,     // the last level there is; 0: there are no mip levels
    input  logic        up,       // the level after the pixel's own, if there is one

    output logic signed [19:0] u, // 20 clocks later: sixteenths of a texel of the level
    output logic signed [19:0] v,
    output logic [3:0]  level,    // with them: 0 .. last
    output logic [3:0]  frac,     // sixteenths of the way from the pixel's own level to the next

    output logic [4:0]  zeros,    // a clock later: n,
    output logic [16:0] recip     //   and 18 clocks later: r (both from registers)
);
    localparam int unsigned DIV = 16;   // clocks the reciprocal takes

    // The number of zero bits above the first 1: 31 if there is none.
    function automatic logic [4:0] leading_zeros(input logic [31:0] x);
        logic [4:0] n;
        n = 5'd31;
        for (int i = 1; i < 32; i++) if (x[i]) n = 5'(31 - i);
        return n;
    endfunction

    // A signed 32-bit number shifted left by n, bits 32..11 of it.
    /* verilator lint_off UNUSEDSIGNAL */
    function automatic logic [21:0] window(input logic [31:0] x, input logic [4:0] n);
        logic [63:0] shifted;
        shifted = {{32{x[31]}}, x} << n;
        return shifted[32:11];
    endfunction

    // What a number's lower 4 bits add to its product with r, in 32nds of a sixteenth of a texel, and the 6: 0 .. 35.
    function automatic logic [5:0] fine(input logic [3:0] low, input logic [16:0] by);
        logic [11:0] part;
        part = (low[0] ? 12'(by[16:9])         : 12'd0) + (low[1] ? {3'd0, by[16:9], 1'b0} : 12'd0)
             + (low[2] ? {2'd0, by[16:9], 2'd0} : 12'd0) + (low[3] ? {1'b0, by[16:9], 3'd0} : 12'd0);
        return part[11:6] + (by[16] ? 6'd0 : 6'd6);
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
    logic [4:0]  n_2;

    // Clocks 3 to 5: the level; then it waits for the division, [k] in clock k.
    // `base`, `fixed` and `last` go along with their pixel until they are used.
    /* verilator lint_off UNUSEDSIGNAL */
    logic [15:0]        base_w [1:3];
    /* verilator lint_on UNUSEDSIGNAL */
    logic               fixed_w [1:2];
    logic [3:0]         last_w [1:4];
    logic               up_w [1:4];
    /* verilator lint_off UNUSEDSIGNAL */
    logic signed [10:0] far_3;    // -31 .. 992
    logic signed [16:0] lod_4;
    /* verilator lint_on UNUSEDSIGNAL */
    logic [3:0]         lw [5:19];
    logic [3:0]         fw [5:19];

    // S and T wait for the reciprocal: [k] is k clocks after clock 2. The lowest 4 bits are what is below the 18.
    logic [21:0] sw [0:DIV];
    logic [21:0] tw [0:DIV];

    logic [16:0] r;

    assign zeros = n_1;
    assign recip = r;

    rast_recip u_recip (
        .clk     (clk),
        .mantissa(mantissa_2),
        .r       (r)
    );

    // Clock 19: in 32nds of a sixteenth of a texel.
    /* verilator lint_off UNUSEDSIGNAL */
    wire signed [35:0] su = $signed(sw[DIV][21:4]) * $signed({1'b0, r});
    wire signed [35:0] tv = $signed(tw[DIV][21:4]) * $signed({1'b0, r});
    logic [24:0] u_19, v_19;
    logic [5:0]  u_fine_19, v_fine_19;

    // Clock 20.
    wire [24:0] u_sum = u_19 + 25'(u_fine_19);
    wire [24:0] v_sum = v_19 + 25'(v_fine_19);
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

        n_2   <= n_1;
        far_3 <= fixed_w[2] ? '0 : $signed({1'b0, n_2, 5'd0}) - $signed({6'd0, mantissa_2[14:10]});
        base_w[1] <= base;
        fixed_w[1] <= fixed;
        fixed_w[2] <= fixed_w[1];
        last_w[1] <= last;
        up_w[1]   <= up;
        for (int k = 2; k <= 3; k++) base_w[k] <= base_w[k-1];
        for (int k = 2; k <= 4; k++) begin
            last_w[k] <= last_w[k-1];
            up_w[k]   <= up_w[k-1];
        end
        lod_4 <= $signed({base_w[3][15], base_w[3]}) + 17'(far_3);
        if (lod_4[16]) begin                                 // below 0
            lw[5] <= 4'd0;
            fw[5] <= 4'd0;
        end else if (lod_4[15:4] >= 12'(last_w[4])) begin    // the last level, or beyond it
            lw[5] <= last_w[4];
            fw[5] <= 4'd0;
        end else begin
            lw[5] <= lod_4[7:4] + 4'(up_w[4]);
            fw[5] <= lod_4[3:0];
        end
        for (int k = 6; k <= 19; k++) begin
            lw[k] <= lw[k-1];
            fw[k] <= fw[k-1];
        end

        u_19      <= su[35:11];
        v_19      <= tv[35:11];
        u_fine_19 <= fine(sw[DIV][3:0], r);
        v_fine_19 <= fine(tw[DIV][3:0], r);

        u     <= $signed(u_sum[24:5]) >>> lw[19];
        v     <= $signed(v_sum[24:5]) >>> lw[19];
        level <= lw[19];
        frac  <= fw[19];
    end
endmodule
