// The texture store: a square picture of up to 2**TB texels a side and its
// smaller copies (half as wide and high, a quarter, ... down to one texel),
// kept in block RAM so that the rasteriser can look into it for every pixel.
//
// A filtered pixel needs four texels at once: one, its right neighbour, and
// the two below them. Whatever the first one is, of those four exactly one
// has an even u and an even v, one an odd u and an even v, and so on. So the
// store is four memories, one for each combination of even and odd, and every
// read asks all four at the same time, each for "its" texel of the four.
// Afterwards the four answers are put back in order.
//
// Where a picture is. Each size of picture has its place: one for the
// picture of 2**TB a side, one for 2**(TB-1), ... and one for the single
// texel, whichever texture they belong to. `k` says which: the picture of
// 2**k texels a side. A quarter of a picture's texels are in each of the
// four memories, so there the places are 4**(TB-1) words, then 4**(TB-2),
// ... 4, 1, and one more for the single texel: a third more than the
// largest picture alone. They are laid one after the other, the largest
// first, which makes a texel's address a matter of wires:
//
//   pair of address bits   TB-1 ..  k   k-1 ..        0
//                           01  ..  01  v[k] u[k] ..  v[1] u[1]
//
// (u and v are below 2**k, so v[k] and u[k] are 0. The pairs of 01 add up
// to the words that all the larger pictures take.) With TB = 8:
//
//   k = 8   0 vvvvvvv uuuuuuu, bits in turn     16384 words from 0
//   k = 7   1 00 vvvvvv uuuuuu, bits in turn     4096 words from 16384
//   k = 6   1 01 00 vvvvv uuuuu, bits in turn    1024 words from 20480
//   ...
//   k = 0   1 01 01 01 01 01 01 01               the word at 21845
//
// The reader gives k and the coordinates of the upper left texel (u0, v0) and
// of the neighbours (u1 to the right, v1 below), already wrapped around at
// the picture's size. For a picture of one texel all four are that texel,
// and u1 is as even as u0: the answer is then taken by what each texel's
// coordinates are, not by where it is among the four.
//
// Reading takes five clocks: one to find the four places, three in the
// memories (rtl/rast/rast_texram.sv) and one to put the answers in order.
// Writing takes effect two clocks later. Reading while writing returns
// nothing useful.
module rast_tex #(
    parameter int unsigned TB = 8      // the largest texture is 2**TB texels a side; at least 2
) (
    input  logic          clk,

    input  logic          wr_en,
    input  logic [3:0]    wr_k,       // into the picture of 2**wr_k texels a side; at most TB
    input  logic [TB-1:0] wr_u,       // below 2**wr_k
    input  logic [TB-1:0] wr_v,
    input  logic [15:0]   wr_data,

    input  logic [3:0]    k,          // from the picture of 2**k texels a side; at most TB
    input  logic [TB-1:0] u0,         // all four below 2**k
    input  logic [TB-1:0] v0,
    input  logic [TB-1:0] u1,
    input  logic [TB-1:0] v1,
    output logic [15:0]   t00,        // texel (u0, v0), five clocks later
    output logic [15:0]   t01,        // texel (u1, v0)
    output logic [15:0]   t10,        // texel (u0, v1)
    output logic [15:0]   t11         // texel (u1, v1)
);
    if (TB < 2) begin : g_check
        $error("rast_tex: TB must be at least 2");
    end

    localparam int unsigned AW    = 2 * TB - 1;
    localparam int unsigned WORDS = (4**TB - 1) / 3 + 1;     // in each of the four memories

    // Where a texel of the picture of 2**size texels a side is in its memory.
    /* verilator lint_off UNUSEDSIGNAL */
    function automatic logic [AW-1:0] place(input logic [3:0] size, input logic [TB-1:0] u, input logic [TB-1:0] v);
        logic [TB:0]     ue, ve;
        logic [2*TB-1:0] at;
        ue = {1'b0, u};
        ve = {1'b0, v};
        for (int j = 0; j < TB; j++) at[2*j +: 2] = (4'(j) >= size) ? 2'b01 : {ve[j+1], ue[j+1]};
        return at[AW-1:0];
    endfunction
    /* verilator lint_on UNUSEDSIGNAL */

    // A write goes through a register first: it comes from one place and
    // goes to block RAMs all over the chip.
    logic          wr_q;
    logic [1:0]    wr_bank_q;      // {v is odd, u is odd}
    logic [AW-1:0] wr_at_q;
    logic [15:0]   wr_data_q;

    always_ff @(posedge clk) begin
        wr_q      <= wr_en;
        wr_bank_q <= {wr_v[0], wr_u[0]};
        wr_at_q   <= place(wr_k, wr_u, wr_v);
        wr_data_q <= wr_data;
    end

    // Memory {v is odd, u is odd}.
    logic [15:0] bank_q [4];

    for (genvar b = 0; b < 4; b++) begin : g_bank
        wire          odd_u = 1'(b);
        wire          odd_v = 1'(b >> 1);
        wire [TB-1:0] u     = (u0[0] == odd_u) ? u0 : u1;   // the one of the two that is in this memory
        wire [TB-1:0] v     = (v0[0] == odd_v) ? v0 : v1;

        logic [AW-1:0] at_q;

        always_ff @(posedge clk) at_q <= place(k, u, v);

        rast_texram #(.WORDS(WORDS), .AW(AW)) u_ram (
            .clk    (clk),
            .wr_en  (wr_q && wr_bank_q == 2'(b)),
            .wr_addr(wr_at_q),
            .wr_data(wr_data_q),
            .rd_addr(at_q),
            .rd_data(bank_q[b])
        );
    end

    // Whether each coordinate was odd, alongside the read.
    logic odd_u0 [1:4], odd_u1 [1:4], odd_v0 [1:4], odd_v1 [1:4];

    always_ff @(posedge clk) begin
        odd_u0[1] <= u0[0];
        odd_u1[1] <= u1[0];
        odd_v0[1] <= v0[0];
        odd_v1[1] <= v1[0];
        for (int i = 2; i <= 4; i++) begin
            odd_u0[i] <= odd_u0[i-1];
            odd_u1[i] <= odd_u1[i-1];
            odd_v0[i] <= odd_v0[i-1];
            odd_v1[i] <= odd_v1[i-1];
        end
        t00 <= bank_q[{odd_v0[4], odd_u0[4]}];
        t01 <= bank_q[{odd_v0[4], odd_u1[4]}];
        t10 <= bank_q[{odd_v1[4], odd_u0[4]}];
        t11 <= bank_q[{odd_v1[4], odd_u1[4]}];
    end
endmodule
