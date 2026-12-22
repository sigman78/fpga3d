// Simulation top for test_rast_prim_assembly.py: the vertex buffer and
// rtl/rast/rast_prim_assembly.sv on a list of 74 words, as the register
// block has them. The test writes vertices into the vertex buffer, a word a
// clock, and with `go` gives three vertices' indices and the mode.
//
// A word goes into the list as in rtl/rast/rast_regs.sv: through a register,
// so it is there two clocks after its `wr`; a word for the vertex buffer goes
// through a register too. `done` here is a clock after the module's own,
// when the last word is in the list: the test reads the whole list then.
// Also kept here: which places were written, a place written twice or with
// the module's `done` or while it is idle, and the clocks from `go` to
// `done`.
module tb_prim_assembly #(
    parameter int unsigned IW = 8
) (
    input  logic            clk,
    input  logic            rst,

    input  logic            vtx_we,        // write a word of a vertex
    input  logic [IW+3:0]   vtx_waddr,     //   the vertex's index and the word within it
    input  logic [15:0]     vtx_wdata,

    input  logic            go,
    input  logic [3*IW-1:0] indices,     // taken with `go`, like the mode and the LOD base
    input  logic            shade,
    input  logic            texture,
    input  logic            persp,
    input  logic            mip,
    input  logic            two,
    input  logic [15:0]     lod_base,
    input  logic [1183:0]    first,       // what the list holds before, word 0 lowest: taken with `go`

    output logic            busy,
    output logic            done,
    output logic            swapped,

    output logic [1183:0]    list,
    output logic [73:0]     written,     // which places, since the last `go`
    output logic            bad_write,
    output logic [15:0]     clocks       // from `go` to `done`
);
    logic [3*IW-1:0] indices_q;
    logic            shade_q, texture_q, persp_q, mip_q, two_q;
    logic [15:0]     lod_base_q;

    // ---- the vertex buffer ---------------------------------------------------------------
    logic          vtx_we_q;
    logic [IW+3:0] vtx_waddr_q;
    logic [15:0]   vtx_wdata_q;
    logic [IW+3:0] rd_at;
    logic [15:0]   rd_data;

    always_ff @(posedge clk) begin
        vtx_we_q      <= vtx_we && !rst;
        vtx_waddr_q   <= vtx_waddr;
        vtx_wdata_q <= vtx_wdata;
    end

    ram_dual_clock #(.WIDTH(16), .DEPTH(1 << (IW + 4))) u_vtx_ram (
        .wr_clk (clk),
        .wr_en  (vtx_we_q),
        .wr_addr(vtx_waddr_q),
        .wr_data(vtx_wdata_q),
        .rd_clk (clk),
        .rd_addr(rd_at),
        .rd_data(rd_data)
    );

    // ---- the module ----------------------------------------------------------------------
    logic        go_q;          // a clock after `go`, as the register block starts it
    logic        wr, asm_done;
    logic [6:0]  wr_at;
    logic [15:0] wr_data;

    rast_prim_assembly #(.IW(IW)) u_assembly (
        .clk,
        .rst,
        .go      (go_q),
        .indices (indices_q),
        .shade   (shade_q),
        .texture (texture_q),
        .persp   (persp_q),
        .mip     (mip_q),
        .two     (two_q),
        .lod_base   (lod_base_q),
        .rd_at,
        .rd_data,
        .wr,
        .wr_at,
        .wr_data,
        .done    (asm_done),
        .swapped
    );

    // ---- the list, and what is counted ---------------------------------------------------
    logic        param_we;
    logic [6:0]  param_at;
    logic [15:0] param_word;
    logic        working;      // from `go` to `done`

    assign busy = working;

    always_ff @(posedge clk) begin
        go_q     <= go && !rst;
        done     <= asm_done && working && !rst;
        param_we <= 1'b0;
        if (param_we) list[16*param_at +: 16] <= param_word;
        if (wr) begin
            param_we   <= 1'b1;
            param_at   <= wr_at;
            param_word <= wr_data;
            if (written[wr_at] || asm_done || !working) bad_write <= 1'b1;
            written[wr_at] <= 1'b1;
        end
        if (asm_done) working <= 1'b0;
        if (working) clocks <= clocks + 16'd1;

        if (go) begin
            list      <= first;
            indices_q <= indices;
            {shade_q, texture_q, persp_q, mip_q, two_q} <= {shade, texture, persp, mip, two};
            lod_base_q   <= lod_base;
            written   <= '0;
            bad_write <= 1'b0;
            clocks    <= 16'd0;
            working   <= 1'b1;
        end
        if (rst) working <= 1'b0;
    end
endmodule
