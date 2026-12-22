// Simulation top for test_rast_edge_setup.py: rast_edge_setup, and what the
// register block will do with its words: keep them in a list. The test then
// reads a whole list at once and need not watch every clock. Also counted
// here: the clocks a setup takes, and words written twice or to a place past
// 18.
module tb_edge_setup (
    input  logic         clk,
    input  logic         rst,

    input  logic         go,
    input  logic [95:0]  verts,
    input  logic [10:0]  height,
    input  logic         cull,        // back-face culling, and the direction that is not wanted
    input  logic         cull_left,

    output logic         busy,
    output logic         done,
    output logic         reject,

    output logic [303:0] list,        // words 0 to 18 as written, word 0 lowest
    output logic [18:0]  written,     // which of them, since the last `go`
    output logic         bad_write,   // a place written twice, or past 18, or a write with `done`
    output logic [15:0]  clocks       // from `go` to `done`
);
    logic        wr;
    logic [4:0]  wr_at;
    logic [15:0] wr_data;

    // What edge setup has for attribute setup: not looked at here
    // (tb_attr_setup.sv has the two together).
    /* verilator lint_off UNUSEDSIGNAL */
    logic               area_known;
    logic [95:0]        verts_q;
    logic [31:0]        area;
    logic               left;
    logic [10:0]        top_row;
    logic signed [15:0] long_x;
    logic signed [16:0] long_step;
    /* verilator lint_on UNUSEDSIGNAL */

    rast_edge_setup u_edge_setup (.*);

    logic counting;

    always_ff @(posedge clk) begin
        if (done) counting <= 1'b0;
        if (go) begin                 // (also in the clock of the `done` before)
            written   <= '0;
            bad_write <= 1'b0;
            clocks    <= 16'd0;
            counting  <= 1'b1;
        end else if (counting && !done) clocks <= clocks + 16'd1;

        if (wr) begin
            if (wr_at > 5'd18 || done) bad_write <= 1'b1;
            else begin
                list[16*wr_at +: 16] <= wr_data;
                if (written[wr_at]) bad_write <= 1'b1;
                written[wr_at] <= 1'b1;
            end
        end
        if (rst) counting <= 1'b0;
    end
endmodule
