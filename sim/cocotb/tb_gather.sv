// Simulation top for test_rast_gather.py: the memory of kept corners and
// rtl/rast/rast_gather.sv on a list of 62 words, as the register block has
// them. The test writes corners into the memory, a word a clock, and with
// `go` gives three corners' numbers and the mode.
//
// A word goes into the list as in rtl/rast/rast_regs.sv: through a register,
// so it is there two clocks after its `wr`; a word for the memory goes
// through a register too. `done` here is a clock after the module's own,
// when the last word is in the list: the test reads the whole list then.
// Also kept here: which places were written, a place written twice or with
// the module's `done` or while it is idle, and the clocks from `go` to
// `done`.
module tb_gather #(
    parameter int unsigned NW = 8
) (
    input  logic            clk,
    input  logic            rst,

    input  logic            keep,        // write a word of a kept corner
    input  logic [NW+3:0]   keep_at,     //   the corner's number and the word within it
    input  logic [15:0]     keep_word,

    input  logic            go,
    input  logic [3*NW-1:0] numbers,     // taken with `go`, like the mode and the level
    input  logic            shade,
    input  logic            texture,
    input  logic            persp,
    input  logic            mip,
    input  logic [15:0]     level,
    input  logic [991:0]    first,       // what the list holds before, word 0 lowest: taken with `go`

    output logic            busy,
    output logic            done,
    output logic            swapped,

    output logic [991:0]    list,
    output logic [61:0]     written,     // which places, since the last `go`
    output logic            bad_write,
    output logic [15:0]     clocks       // from `go` to `done`
);
    logic [3*NW-1:0] numbers_q;
    logic            shade_q, texture_q, persp_q, mip_q;
    logic [15:0]     level_q;

    // ---- the memory of corners -----------------------------------------------------------
    logic          keep_q;
    logic [NW+3:0] keep_at_q;
    logic [15:0]   keep_word_q;
    logic [NW+3:0] rd_at;
    logic [15:0]   rd_data;

    always_ff @(posedge clk) begin
        keep_q      <= keep && !rst;
        keep_at_q   <= keep_at;
        keep_word_q <= keep_word;
    end

    ram_dual_clock #(.WIDTH(16), .DEPTH(1 << (NW + 4))) u_kept (
        .wr_clk (clk),
        .wr_en  (keep_q),
        .wr_addr(keep_at_q),
        .wr_data(keep_word_q),
        .rd_clk (clk),
        .rd_addr(rd_at),
        .rd_data(rd_data)
    );

    // ---- the module ----------------------------------------------------------------------
    logic        go_q;          // a clock after `go`, as the register block starts it
    logic        wr, gather_done;
    logic [5:0]  wr_at;
    logic [15:0] wr_data;

    rast_gather #(.NW(NW)) u_gather (
        .clk,
        .rst,
        .go      (go_q),
        .numbers (numbers_q),
        .shade   (shade_q),
        .texture (texture_q),
        .persp   (persp_q),
        .mip     (mip_q),
        .level   (level_q),
        .rd_at,
        .rd_data,
        .wr,
        .wr_at,
        .wr_data,
        .done    (gather_done),
        .swapped
    );

    // ---- the list, and what is counted ---------------------------------------------------
    logic        param_we;
    logic [5:0]  param_at;
    logic [15:0] param_word;
    logic        working;      // from `go` to `done`

    assign busy = working;

    always_ff @(posedge clk) begin
        go_q     <= go && !rst;
        done     <= gather_done && working && !rst;
        param_we <= 1'b0;
        if (param_we) list[16*param_at +: 16] <= param_word;
        if (wr) begin
            param_we   <= 1'b1;
            param_at   <= wr_at;
            param_word <= wr_data;
            if (written[wr_at] || gather_done || !working) bad_write <= 1'b1;
            written[wr_at] <= 1'b1;
        end
        if (gather_done) working <= 1'b0;
        if (working) clocks <= clocks + 16'd1;

        if (go) begin
            list      <= first;
            numbers_q <= numbers;
            {shade_q, texture_q, persp_q, mip_q} <= {shade, texture, persp, mip};
            level_q   <= level;
            written   <= '0;
            bad_write <= 1'b0;
            clocks    <= 16'd0;
            working   <= 1'b1;
        end
        if (rst) working <= 1'b0;
    end
endmodule
