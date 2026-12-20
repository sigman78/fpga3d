// Simulation top for test_rast_values.py: the edges' set-up and the stepped
// values' set-up one after the other on one list, as the register block will
// have them. `go` takes a list as the PC would have sent it (the corners in
// places 0 to 5, the values at the corners in theirs) and starts the edges'
// set-up; its `done` starts the values', unless there is nothing to draw.
//
// A word goes into the list as in rtl/rast/rast_regs.sv: through a register,
// so it is there two clocks after its `wr`. `done` here is a clock after the
// modules' own, when the last word is in the list: the test reads the whole
// list then. Also kept here: which places were written, a place written
// twice or with a module's `done`, and the clocks from `go` to `done`.
module tb_values (
    input  logic         clk,
    input  logic         rst,

    input  logic         go,
    input  logic [991:0] first,       // the list as sent, word 0 lowest
    input  logic [10:0]  height,
    input  logic         shade,       // the mode: taken with `go`, as the mode register holds it
    input  logic         texture,
    input  logic         persp,

    output logic         busy,
    output logic         done,        // one clock: a clock after the values' set-up's, or the edges' with `none`
    output logic         none,

    output logic [991:0] list,
    output logic [61:0]  written,     // which places, since the last `go`
    output logic         bad_write,   // a place written twice, or by both at once, or with `done`
    output logic [15:0]  clocks,      // from `go` to `done`
    output logic [15:0]  values_clocks   // of them, the values' set-up
);
    logic shade_q, texture_q, persp_q;

    // ---- the edges' set-up -------------------------------------------------------------
    /* verilator lint_off UNUSEDSIGNAL */
    logic        setup_busy;
    /* verilator lint_on UNUSEDSIGNAL */
    logic        setup_wr, setup_done;
    logic [4:0]  setup_at;
    logic [15:0] setup_word;

    logic [95:0]        kept;
    logic [31:0]        area;
    logic               left;
    logic [10:0]        top_row;
    logic signed [15:0] long_x;
    logic signed [16:0] long_step;

    rast_setup u_setup (
        .clk,
        .rst,
        .go     (go),
        .corners(first[95:0]),
        .height,
        .busy   (setup_busy),
        .wr     (setup_wr),
        .wr_at  (setup_at),
        .wr_data(setup_word),
        .done   (setup_done),
        .none,
        .kept,
        .area,
        .left,
        .top_row,
        .long_x,
        .long_step
    );

    // ---- the values' ---------------------------------------------------------------------
    logic        values_go, values_busy, values_wr, values_done;
    logic [5:0]  rd_at, values_at;
    logic [15:0] values_word;

    rast_values u_values (
        .clk,
        .rst,
        .go       (values_go),
        .shade    (shade_q),
        .texture  (texture_q),
        .persp    (persp_q),
        .corners  (kept),
        .area,
        .left,
        .top_row,
        .long_x,
        .long_step,
        .rd_at,
        .rd_data  (list[16*rd_at +: 16]),
        .wr       (values_wr),
        .wr_at    (values_at),
        .wr_data  (values_word),
        .busy     (values_busy),
        .done     (values_done)
    );

    // ---- the list, and what is counted ---------------------------------------------------
    logic        param_we;
    logic [5:0]  param_at;
    logic [15:0] param_word;
    logic        working;      // from `go` to `done`

    wire         any_wr   = setup_wr || values_wr;
    wire [5:0]   at       = setup_wr ? 6'(setup_at) : values_at;
    wire         done_now = values_done || (setup_done && none);

    assign busy = working;

    always_ff @(posedge clk) begin
        done      <= done_now && working && !rst;
        values_go <= setup_done && !none && !rst;
        param_we  <= 1'b0;
        if (param_we) list[16*param_at +: 16] <= param_word;
        if (any_wr) begin
            param_we   <= 1'b1;
            param_at   <= at;
            param_word <= setup_wr ? setup_word : values_word;
            if (written[at] || (setup_wr && values_wr) || done_now || !working) bad_write <= 1'b1;
            written[at] <= 1'b1;
        end
        if (done_now) working <= 1'b0;
        if (working) clocks <= clocks + 16'd1;
        if (values_busy) values_clocks <= values_clocks + 16'd1;

        if (go) begin                 // (also in the clock of the `done` before)
            list          <= first;
            {shade_q, texture_q, persp_q} <= {shade, texture, persp};
            written       <= '0;
            bad_write     <= 1'b0;
            clocks        <= 16'd0;
            values_clocks <= 16'd0;
            working       <= 1'b1;
        end
        if (rst) working <= 1'b0;
    end
endmodule
