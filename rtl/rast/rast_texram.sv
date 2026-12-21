// A memory of WORDS 16-bit words in block RAM, read three clocks after the
// address; a read can start in every clock.
//
// It is built of 1024-word blocks, one block RAM each. A block RAM's output
// arrives late in the clock, and choosing among many takes time as well, so
// the choice is made in two steps with a register after each (as in
// rtl/rast/rast_depth.sv): among the four blocks of a group, and then among
// the groups. A memory of one block has the same two registers, to behave
// the same.
//
// The first step is among four and not a register for each block, because
// of where the wires go. The block RAMs of a large memory stand all over the
// chip, and with a register for each, every block's 16 bits went all the way
// to where the choice was made: of all the design's wire, a third was these
// (docs/hist/2026-12-21-routing-congestion.md). A group's choice and its
// register can stand next to its four blocks, and only a quarter of the
// wires go far.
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

    localparam int unsigned GB = (BW >= 2) ? 2 : BW;   // bits of a block's number within its group
    localparam int unsigned GROUPS = 2**(BW - GB);

    logic [15:0]   block_d [2**BW];        // each block's word (zero for blocks that do not exist)
    logic [15:0]   group_q [GROUPS];       // each group's register
    logic [BW-1:0] block_1;              // the block a read is for, a clock later

    for (genvar b = 0; b < 2**BW; b++) begin : g_block
        if (b < BLOCKS) begin : g_ram
            ram_dual_clock #(.WIDTH(16), .DEPTH(1024)) u_ram (
                .wr_clk (clk),
                .wr_en  (wr_en && wr_at[BW+9:10] == BW'(b)),
                .wr_addr(wr_at[9:0]),
                .wr_data(wr_data),
                .rd_clk (clk),
                .rd_addr(rd_at[9:0]),
                .rd_data(block_d[b])
            );
        end else begin : g_none
            assign block_d[b] = '0;
        end
    end

    for (genvar g = 0; g < GROUPS; g++) begin : g_group
        always_ff @(posedge clk) group_q[g] <= block_d[BW'(g * 2**GB) | BW'(block_1[GB-1:0])];
    end

    always_ff @(posedge clk) block_1 <= rd_at[BW+9:10];

    if (GROUPS > 1) begin : g_many
        logic [BW-GB-1:0] group_2;         // its group, two clocks later

        always_ff @(posedge clk) begin
            group_2 <= block_1[BW-1:GB];
            rd_data <= group_q[group_2];
        end
    end else begin : g_one
        always_ff @(posedge clk) rd_data <= group_q[0];
    end
endmodule
