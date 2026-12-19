// The texture store: a square picture of up to 2**TB texels a side, kept in
// block RAM so that the rasteriser can look into it for every pixel.
//
// A filtered pixel needs four texels at once: one, its right neighbour, and
// the two below them. Whatever the first one is, of those four exactly one
// has an even u and an even v, one an odd u and an even v, and so on. So the
// store is four memories, one for each combination of even and odd, and every
// read asks all four at the same time, each for "its" texel of the four.
// Afterwards the four answers are put back in order.
//
// The reader gives the coordinates of the upper left texel (u0, v0) and of
// the neighbours (u1 to the right, v1 below), already wrapped around at the
// texture's size. For a texture of one texel all four are that texel, and
// u1 is as even as u0: the answer is then taken by what each texel's
// coordinates are, not by where it is among the four.
//
// Reading takes four clocks: three in the memories (rtl/rast/rast_texram.sv)
// and one to put the answers in order. Writing takes effect two clocks later.
// Reading while writing returns nothing useful.
module rast_tex #(
    parameter int unsigned TB = 8      // the largest texture is 2**TB texels a side; at least 2
) (
    input  logic          clk,

    input  logic          wr_en,
    input  logic [TB-1:0] wr_u,
    input  logic [TB-1:0] wr_v,
    input  logic [15:0]   wr_data,

    input  logic [TB-1:0] u0,
    input  logic [TB-1:0] v0,
    input  logic [TB-1:0] u1,
    input  logic [TB-1:0] v1,
    output logic [15:0]   t00,        // texel (u0, v0), four clocks later
    output logic [15:0]   t01,        // texel (u1, v0)
    output logic [15:0]   t10,        // texel (u0, v1)
    output logic [15:0]   t11         // texel (u1, v1)
);
    if (TB < 2) begin : g_check
        $error("rast_tex: TB must be at least 2");
    end

    // A write goes through a register first: it comes from one place and
    // goes to block RAMs all over the chip.
    logic          wr_q;
    logic [TB-1:0] wr_u_q, wr_v_q;
    logic [15:0]   wr_data_q;

    always_ff @(posedge clk) begin
        wr_q      <= wr_en;
        wr_u_q    <= wr_u;
        wr_v_q    <= wr_v;
        wr_data_q <= wr_data;
    end

    // Memory {v is odd, u is odd}. Within it a texel is at {v / 2, u / 2}.
    logic [15:0] bank_q [4];

    for (genvar b = 0; b < 4; b++) begin : g_bank
        wire          odd_u = 1'(b);
        wire          odd_v = 1'(b >> 1);
        /* verilator lint_off UNUSEDSIGNAL */
        wire [TB-1:0] u     = (u0[0] == odd_u) ? u0 : u1;   // the one of the two that is in this memory
        wire [TB-1:0] v     = (v0[0] == odd_v) ? v0 : v1;
        /* verilator lint_on UNUSEDSIGNAL */

        rast_texram #(.AW(2 * (TB - 1))) u_ram (
            .clk    (clk),
            .wr_en  (wr_q && wr_u_q[0] == odd_u && wr_v_q[0] == odd_v),
            .wr_addr({wr_v_q[TB-1:1], wr_u_q[TB-1:1]}),
            .wr_data(wr_data_q),
            .rd_addr({v[TB-1:1], u[TB-1:1]}),
            .rd_data(bank_q[b])
        );
    end

    // Whether each coordinate was odd, alongside the read.
    logic odd_u0 [1:3], odd_u1 [1:3], odd_v0 [1:3], odd_v1 [1:3];

    always_ff @(posedge clk) begin
        odd_u0[1] <= u0[0];
        odd_u1[1] <= u1[0];
        odd_v0[1] <= v0[0];
        odd_v1[1] <= v1[0];
        for (int i = 2; i <= 3; i++) begin
            odd_u0[i] <= odd_u0[i-1];
            odd_u1[i] <= odd_u1[i-1];
            odd_v0[i] <= odd_v0[i-1];
            odd_v1[i] <= odd_v1[i-1];
        end
        t00 <= bank_q[{odd_v0[3], odd_u0[3]}];
        t01 <= bank_q[{odd_v0[3], odd_u1[3]}];
        t10 <= bank_q[{odd_v1[3], odd_u0[3]}];
        t11 <= bank_q[{odd_v1[3], odd_u1[3]}];
    end
endmodule
