// A memory of 2**AW 16-bit words in block RAM, read three clocks after the
// address; a read can start in every clock.
//
// Above 1024 words it is built of 1024-word blocks, one block RAM each. A
// block RAM's output arrives late in the clock, and choosing among several
// takes time as well, so each block's output goes into a register of its own
// and the choice among those into another (as in rtl/rast/rast_depth.sv).
// Smaller memories have the same two registers, to behave the same.
//
// A read of a word in the clock it is written, or in the two clocks after,
// may return the old or the new word.
module rast_texram #(
    parameter int unsigned AW = 14
) (
    input  logic          clk,

    input  logic          wr_en,
    input  logic [AW-1:0] wr_addr,
    input  logic [15:0]   wr_data,

    input  logic [AW-1:0] rd_addr,
    output logic [15:0]   rd_data     // three clocks later
);
    if (AW <= 10) begin : g_one
        logic [15:0] q, q_1;

        ram_dual_clock #(.WIDTH(16), .DEPTH(2**AW)) u_ram (
            .wr_clk(clk), .wr_en(wr_en), .wr_addr(wr_addr), .wr_data(wr_data),
            .rd_clk(clk), .rd_addr(rd_addr), .rd_data(q)
        );

        always_ff @(posedge clk) begin
            q_1     <= q;
            rd_data <= q_1;
        end
    end else begin : g_many
        localparam int unsigned BW = AW - 10;   // bits of a block number

        logic [15:0]   block_q [2**BW];
        logic [BW-1:0] block_1, block_2;        // the block a read is for, one and two clocks later

        for (genvar b = 0; b < 2**BW; b++) begin : g_block
            logic [15:0] q;

            ram_dual_clock #(.WIDTH(16), .DEPTH(1024)) u_ram (
                .wr_clk (clk),
                .wr_en  (wr_en && wr_addr[AW-1:10] == BW'(b)),
                .wr_addr(wr_addr[9:0]),
                .wr_data(wr_data),
                .rd_clk (clk),
                .rd_addr(rd_addr[9:0]),
                .rd_data(q)
            );

            always_ff @(posedge clk) block_q[b] <= q;
        end

        always_ff @(posedge clk) begin
            block_1 <= rd_addr[AW-1:10];
            block_2 <= block_1;
            rd_data <= block_q[block_2];
        end
    end
endmodule
