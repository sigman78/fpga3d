// Simulation top for test_rast_attr_setup.py: edge setup and attribute setup
// one after the other on one list, as the register block will have them.
// `go` takes a list as the PC would have sent it (the vertex positions in
// places 0 to 5, the vertex attributes in theirs) and starts edge setup; its
// `done` starts attribute setup, unless the triangle is rejected.
//
// Attribute setup makes the reciprocal of the area while edge setup still
// works (its `area_known`), and has it long before it is started. With
// `again` (taken with `go`) the bench says `area_known` a second time,
// AGAIN_AFTER clocks before it starts attribute setup: then the reciprocal
// is not there yet, and attribute setup must wait for it.
//
// A word goes into the list as in rtl/rast/rast_regs.sv: through a register,
// so it is there two clocks after its `wr`. `done` here is a clock after the
// modules' own, when the last word is in the list: the test reads the whole
// list then. Also kept here: which places were written, a place written
// twice or with a module's `done`, and the clocks from `go` to `done`.
module tb_attr_setup #(
    parameter int unsigned AGAIN_AFTER = 6     // 2 to 8
) (
    input  logic         clk,
    input  logic         rst,

    input  logic         go,
    input  logic [1279:0] first,       // the list as sent, word 0 lowest
    input  logic [10:0]  height,
    input  logic         shade,       // the mode: taken with `go`, as the mode register holds it
    input  logic         texture,
    input  logic         persp,
    input  logic         two,
    input  logic         with_alpha,
    input  logic         persp_color,
    input  logic         again,       // the reciprocal is begun again just before attribute setup is started

    output logic         busy,
    output logic         done,        // one clock: a clock after attribute setup's, or edge setup's with `reject`
    output logic         reject,

    output logic [1279:0] list,
    output logic [79:0]  written,     // which places, since the last `go`
    output logic         bad_write,   // a place written twice, or by both at once, or with `done`
    output logic [15:0]  clocks,      // from `go` to `done`
    output logic [15:0]  attr_clocks  // of them, attribute setup
);
    logic shade_q, texture_q, persp_q, two_q, alpha_q, color_q, again_q;

    // ---- edge setup --------------------------------------------------------------------
    /* verilator lint_off UNUSEDSIGNAL */
    logic        edge_busy;
    /* verilator lint_on UNUSEDSIGNAL */
    logic        edge_wr, edge_done, edge_area_known;
    logic [4:0]  edge_at;
    logic [15:0] edge_word;

    logic [95:0]        verts_q;
    logic [31:0]        area;
    logic               left;
    logic [10:0]        top_row;
    logic signed [15:0] long_x;
    logic signed [16:0] long_step;

    rast_edge_setup u_edge_setup (
        .clk,
        .rst,
        .go     (go),
        .verts(first[95:0]),
        .height,
        .cull     (1'b0),
        .cull_left(1'b0),
        .busy   (edge_busy),
        .wr     (edge_wr),
        .wr_at  (edge_at),
        .wr_data(edge_word),
        .done   (edge_done),
        .reject,
        .area_known(edge_area_known),
        .verts_q,
        .area,
        .left,
        .top_row,
        .long_x,
        .long_step
    );

    // ---- attribute setup -----------------------------------------------------------------
    logic        attr_go, attr_busy, attr_wr, attr_done;
    logic [2:0]  attr_soon;    // counts down to attribute setup's start, after a second `area_known`
    logic [6:0]  rd_at, attr_at;
    logic [15:0] attr_word;

    rast_attr_setup u_attr_setup (
        .clk,
        .rst,
        .area_known(edge_area_known || (edge_done && !reject && again_q)),
        .go       (attr_go),
        .shade    (shade_q),
        .with_alpha(alpha_q),
        .persp_color(color_q),
        .texture  (texture_q),
        .persp    (persp_q),
        .two      (two_q),
        .verts  (verts_q),
        .area,
        .left,
        .top_row,
        .long_x,
        .long_step,
        .rd_at,
        .rd_data  (list[16*rd_at +: 16]),
        .wr       (attr_wr),
        .wr_at    (attr_at),
        .wr_data  (attr_word),
        .busy     (attr_busy),
        .done     (attr_done)
    );

    // ---- the list, and what is counted ---------------------------------------------------
    logic        param_we;
    logic [6:0]  param_at;
    logic [15:0] param_word;
    logic        working;      // from `go` to `done`

    wire         any_wr   = edge_wr || attr_wr;
    wire [6:0]   at       = edge_wr ? 7'(edge_at) : attr_at;
    wire         done_now = attr_done || (edge_done && reject);

    assign busy = working;

    always_ff @(posedge clk) begin
        done      <= done_now && working && !rst;
        attr_go <= !rst && ((edge_done && !reject && !again_q) || attr_soon == 3'd1);
        if (attr_soon != 3'd0) attr_soon <= attr_soon - 3'd1;
        if (edge_done && !reject && again_q) attr_soon <= 3'(AGAIN_AFTER - 1);
        param_we  <= 1'b0;
        if (param_we) list[16*param_at +: 16] <= param_word;
        if (any_wr) begin
            param_we   <= 1'b1;
            param_at   <= at;
            param_word <= edge_wr ? edge_word : attr_word;
            if (written[at] || (edge_wr && attr_wr) || done_now || !working) bad_write <= 1'b1;
            written[at] <= 1'b1;
        end
        if (done_now) working <= 1'b0;
        if (working) clocks <= clocks + 16'd1;
        if (attr_busy) attr_clocks <= attr_clocks + 16'd1;

        if (go) begin                 // (also in the clock of the `done` before)
            list          <= first;
            {shade_q, texture_q, persp_q, two_q, alpha_q, color_q, again_q} <= {shade, texture, persp, two, with_alpha, persp_color, again};
            written       <= '0;
            bad_write     <= 1'b0;
            clocks        <= 16'd0;
            attr_clocks <= 16'd0;
            working       <= 1'b1;
        end
        if (rst) begin
            working   <= 1'b0;
            attr_soon <= 3'd0;
        end
    end
endmodule
