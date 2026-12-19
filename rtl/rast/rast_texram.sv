// A memory of WORDS 16-bit words in block RAM, read three clocks after the
// address; a read can start in every clock.
//
// It is built of 1024-word blocks, one block RAM each. A block RAM's output
// arrives late in the clock, and choosing among several takes time as well,
// so each block's output goes into a register of its own and the choice
// among those into another (as in rtl/rast/rast_depth.sv). A memory of one
// block has the same two registers, to behave the same.
//
// A read of a word in the clock it is written, or in the two clocks after,
// may return the old or the new word. Addresses from WORDS up do not exist:
// do not write them, and what a read returns means nothing.
module rast_texram #(
    parameter int unsigned WORDS = 16384,
    parameter int unsigned AW    = 14,       // of the addresses: 2**AW must not be below WORDS

    localparam int unsigned BLOCKS = (WORDS + 1023) / 1024,
    localparam int unsigned BW     = (BLOCKS > 1) ? $clog2(BLOCKS) : 1    // bits of a block number
) (
    input  logic          clk,

    input  logic          wr_en,
    input  logic [AW-1:0] wr_addr,
    input  logic [15:0]   wr_data,

    input  logic [AW-1:0] rd_addr,
    output logic [15:0]   rd_data     // three clocks later
);
    // The addresses as block number and place in the block.
    wire [BW+9:0] wr_at = (BW + 10)'(wr_addr);
    wire [BW+9:0] rd_at = (BW + 10)'(rd_addr);

    logic [15:0]   block_q [2**BW];        // each block's register (zero for blocks that do not exist)
    logic [BW-1:0] block_1, block_2;       // the block a read is for, one and two clocks later

    for (genvar b = 0; b < 2**BW; b++) begin : g_block
        if (b < BLOCKS) begin : g_ram
            logic [15:0] q;

            ram_dual_clock #(.WIDTH(16), .DEPTH(1024)) u_ram (
                .wr_clk (clk),
                .wr_en  (wr_en && wr_at[BW+9:10] == BW'(b)),
                .wr_addr(wr_at[9:0]),
                .wr_data(wr_data),
                .rd_clk (clk),
                .rd_addr(rd_at[9:0]),
                .rd_data(q)
            );

            always_ff @(posedge clk) block_q[b] <= q;
        end else begin : g_none
            assign block_q[b] = '0;
        end
    end

    always_ff @(posedge clk) begin
        block_1 <= rd_at[BW+9:10];
        block_2 <= block_1;
        rd_data <= block_q[block_2];
    end
endmodule
