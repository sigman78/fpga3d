// The depth buffer: one 16-bit depth per pixel, in block RAM.
//
// It is built from banks of 1024 words, one block RAM each (75 of them for
// 320x240), for two reasons:
//
//   - Speed. A block RAM's output arrives late in the clock, and choosing one
//     word out of 75 RAMs' outputs takes time as well. So the choice is made
//     in two steps with a register after each: among the four banks of a
//     group, and among the groups. A read takes three clocks: rd_data shows
//     the word of the rd_addr of three clocks before. A read can start in
//     every clock. A group's four block RAMs have to stand side by side, or
//     the first step is too slow: scripts/ram_floorplan.py places them.
//   - Clearing. `clear` writes the same address of all banks at once, so the
//     whole buffer is set to `clear_value` in 1024 clocks instead of one
//     clock per word. `clearing` is high meanwhile; no writes then, and
//     `clear_value` stays as it is.
//
// A read of a word in the clock it is written, or in the two clocks after,
// may return the old or the new word; the rasteriser never does that.
// Addresses from WORDS up do not exist: do not write them, and what a read
// returns means nothing.
module rast_depth #(
    parameter int unsigned WORDS = 320 * 240,

    localparam int unsigned BANKS = (WORDS + 1023) / 1024,
    localparam int unsigned BW    = (BANKS > 1) ? $clog2(BANKS) : 1,   // bits of a bank number
    localparam int unsigned AW    = BW + 10
) (
    input  logic          clk,
    input  logic          rst,        // synchronous, active high

    input  logic          clear,      // one clock: start clearing
    input  logic [15:0]   clear_value, // what every word is set to
    output logic          clearing,

    input  logic [AW-1:0] rd_addr,
    output logic [15:0]   rd_data,    // three clocks later

    input  logic          wr_en,
    input  logic [AW-1:0] wr_addr,
    input  logic [15:0]   wr_data
);
    logic [9:0]    clear_at;
    wire  [9:0]    wr_index = clearing ? clear_at : wr_addr[9:0];
    wire  [15:0]   wr_word  = clearing ? clear_value : wr_data;

    // The choice among the banks in two steps, as in rtl/rast/rast_texram.sv
    // (which says why): among the four banks of a group, next to them, and
    // then among the groups.
    localparam int unsigned GB = (BW >= 2) ? 2 : BW;   // bits of a bank's number within its group
    localparam int unsigned GROUPS = 2**(BW - GB);

    logic [15:0]   bank_d [2**BW];     // each bank's word (zero for banks that do not exist)
    logic [15:0]   group_q [GROUPS];   // each group's register
    logic [BW-1:0] bank_1;             // the bank a read is for, a clock later

    for (genvar b = 0; b < 2**BW; b++) begin : g_bank
        if (b < BANKS) begin : g_ram
            ram_dual_clock #(.WIDTH(16), .DEPTH(1024)) u_ram (
                .wr_clk (clk),
                .wr_en  (clearing || (wr_en && wr_addr[AW-1:10] == BW'(b))),
                .wr_addr(wr_index),
                .wr_data(wr_word),
                .rd_clk (clk),
                .rd_addr(rd_addr[9:0]),
                .rd_data(bank_d[b])
            );
        end else begin : g_none
            assign bank_d[b] = '0;
        end
    end

    for (genvar g = 0; g < GROUPS; g++) begin : g_group
        always_ff @(posedge clk) group_q[g] <= bank_d[BW'(g * 2**GB) | BW'(bank_1[GB-1:0])];
    end

    always_ff @(posedge clk) bank_1 <= rd_addr[AW-1:10];

    if (GROUPS > 1) begin : g_many
        logic [BW-GB-1:0] group_2;     // its group, two clocks later

        always_ff @(posedge clk) begin
            group_2 <= bank_1[BW-1:GB];
            rd_data <= group_q[group_2];
        end
    end else begin : g_one
        always_ff @(posedge clk) rd_data <= group_q[0];
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            clearing <= 1'b0;
            clear_at <= '0;
        end else if (clearing) begin
            clear_at <= clear_at + 10'd1;
            if (clear_at == 10'd1023) clearing <= 1'b0;
        end else if (clear) begin
            clearing <= 1'b1;
            clear_at <= '0;
        end
    end

    // What the user promises (rtl/common/promise.sv; not in the hardware). The
    // rule about reading a word that is being written is the rasteriser's to
    // check, since only it knows which reads it makes use of: see "never a
    // depth read" in rtl/rast/rast_engine.sv.
    promise no_write_while_clearing (.clk, .rst, .kept(!(wr_en && clearing)));
    promise no_write_past_the_end   (.clk, .rst, .kept(!(wr_en && 32'(wr_addr) >= WORDS)));
endmodule
