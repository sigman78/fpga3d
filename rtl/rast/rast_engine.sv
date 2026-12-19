// The rasteriser's engine: draws one triangle.
//
// What is drawn is defined by sim/models/raster_model.py; this is how.
//
// Rows. A triangle has a long edge and, on the other side, two short ones
// after each other. Two edge steppers (rtl/rast/rast_edge.sv) follow the long
// edge and the short edge of the moment. A small state machine goes through
// the rows, four clocks of preparation for each, in which the edges also step
// on to the next row (three clocks):
//
//   S_ROW    more rows?  If the first short edge's rows are done, take the
//            second one's starting values and count its rows (one clock).
//            Else: where the walk starts (at the long edge) and where it
//            stops (at the short edge, or the surface's side). Start the
//            multiplication row * width, and the edges' step.
//   S_ADDR   row * width is there: add the surface's address and the x.
//            How many pixels the walk has to go.
//   S_STEP   the address of the first pixel in memory. The values (depth,
//            colour) go on to the next row's first pixel.
//   S_SPAN   walk along the row, one pixel a clock: to the right if the long
//            edge is the left one, else to the left.
//
// The walk. It starts at the long edge even if that is outside the surface:
// pixels outside are stepped through without drawing, they only move the
// values along. Every other pixel goes into the pipeline below. The walk
// waits when too many pixels are on their way. Whether there is a pixel left
// to do is kept in a flip-flop (`more`), next to a count of them, and so is
// whether the pixel is outside: each clock's decisions start from flip-flops
// and not from a comparison of two 16-bit numbers.
//
// The pixel pipeline never stops, which keeps it simple:
//
//   p0      the pixel: memory address, depth, colour with 8 bits per part,
//           place in the depth buffer. The depth buffer is asked for its value
//   p1      ... which takes three clocks (rtl/rast/rast_depth.sv). Meanwhile
//   p2      the colour becomes the memory's 16 bits (with dithering if on).
//   p3      the value is there: nearer?
//   p4      if so, the new depth is written to the depth buffer, and memory
//           address and colour go into a FIFO.
//
// From the FIFO they go out as memory writes, as fast as the memory takes
// them. Since the pipeline cannot wait, the FIFO must always have room for
// what is in it: the engine counts the pixels on their way, from the walk to
// leaving the FIFO (or failing the depth test), and the walk goes on only
// while that count is below the FIFO's size.
//
// Two pixels of the same address are never in the pipeline together (a
// triangle has every pixel once, and the next one starts after this one has
// finished), so a depth is never read while its newer value is on the way.
module rast_engine #(
    parameter int unsigned AW          = 24,
    parameter int unsigned DEPTH_WORDS = 320 * 240,   // size of the depth buffer
    parameter int unsigned DAW         = 17,          // its address width
    parameter int unsigned PARAMS      = 43,
    parameter int unsigned FIFO_DEPTH  = 32
) (
    input  logic                 clk,
    input  logic                 rst,        // synchronous, active high

    input  logic                 start,      // one clock: draw the triangle in `params`
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [16*PARAMS-1:0] params,     // these and the settings below must not change while `working`
    /* verilator lint_on UNUSEDSIGNAL */
    input  logic [AW-1:0]        dst_base,
    input  logic [10:0]          dst_w,
    input  logic [10:0]          dst_h,
    input  logic                 depth_test,
    input  logic                 depth_write,
    input  logic                 shade,
    input  logic                 dither,
    input  logic [15:0]          color,
    output logic                 working,

    output logic [DAW-1:0]       depth_raddr,
    input  logic [15:0]          depth_rdata,   // three clocks after the address
    output logic                 depth_wr,
    output logic [DAW-1:0]       depth_waddr,
    output logic [15:0]          depth_wdata,

    output logic                 req_valid,     // a memory write
    input  logic                 req_ready,
    output logic [AW-1:0]        req_addr,
    output logic [15:0]          req_wdata
);
    // ---- the parameter words (see rtl/rast/rast_regs.sv) ------------------------
    // (Plain slices of `params`, not a function that picks word k: such a
    // function would read `params` without having it among its arguments,
    // and a simulator need not notice then when the result changes.)
    /* verilator lint_off UNUSEDSIGNAL */
    wire        p_dir   = params[0];            // the long edge is the right one: walk to the left
    wire [15:0] p_y     = params[16*1  +: 16];
    wire [15:0] p_rows1 = params[16*2  +: 16];
    wire [15:0] p_rows2 = params[16*3  +: 16];
    wire [79:0] p_major = params[16*4  +: 80];  // x, step, e, n, d: 16 bits each, x lowest
    wire [79:0] p_min1  = params[16*9  +: 80];
    wire [79:0] p_min2  = params[16*14 +: 80];
    wire [95:0] p_z     = params[16*19 +: 96];  // start, per row, per pixel: 32 bits each
    wire [95:0] p_r     = params[16*25 +: 96];
    wire [95:0] p_g     = params[16*31 +: 96];
    wire [95:0] p_b     = params[16*37 +: 96];
    /* verilator lint_on UNUSEDSIGNAL */

    // ---- rows -----------------------------------------------------------------
    typedef enum logic [2:0] {S_IDLE, S_ROW, S_ADDR, S_STEP, S_SPAN} state_t;
    state_t state;

    logic [15:0] y;           // this row
    logic [15:0] rows;        // rows still to do along this short edge, this one included
    logic        second;      // it is the second short edge

    wire         more_rows = (rows != 16'd0);
    wire         edge_go   = (state == S_ROW) && more_rows;
    wire         change    = (state == S_ROW) && !more_rows && !second;   // on to the second short edge

    /* verilator lint_off UNUSEDSIGNAL */
    wire [79:0]  p_minor = second ? p_min2 : p_min1;   // of this, the step
    /* verilator lint_on UNUSEDSIGNAL */

    logic [15:0] x_major, x_minor;
    logic        extra;       // the long edge has taken its extra pixel

    /* verilator lint_off PINCONNECTEMPTY */
    rast_edge u_major (
        .clk(clk), .rst(rst),
        .load(start), .x0(p_major[15:0]), .e0(p_major[47:32]),
        .go(edge_go), .step(p_major[31:16]), .n(p_major[63:48]), .d(p_major[79:64]),
        .x(x_major), .e(), .extra(extra)
    );

    rast_edge u_minor (
        .clk(clk), .rst(rst),
        .load(start || change),
        .x0(change ? p_min2[15:0]  : p_min1[15:0]),
        .e0(change ? p_min2[47:32] : p_min1[47:32]),
        .go(edge_go), .step(p_minor[31:16]), .n(p_minor[63:48]), .d(p_minor[79:64]),
        .x(x_minor), .e(), .extra()
    );
    /* verilator lint_on PINCONNECTEMPTY */

    // ---- the walk along a row ---------------------------------------------------
    logic               visible;     // the row is on the surface
    logic signed [15:0] px;          // the pixel the walk is at
    logic signed [15:0] stop;        // where the walk ends: walking right, the first pixel not
                                     //   to draw; walking left, the last one to draw
    logic signed [16:0] left;        // pixels still to walk, this one included (negative: none)
    logic               more;        // there are any
    logic               beyond;      // walking left: the pixel is right of the surface
    logic [1:0]         row_lo;      // the row's lowest bits, for dithering
    logic [20:0]        product;     // row * width
    logic [20:0]        at;          // row * width + px: the pixel's number on the surface
    logic [AW-1:0]      line_addr;   // memory address of the row's pixel 0
    logic [AW-1:0]      mem_addr;    // memory address of the pixel

    localparam int unsigned CW = $clog2(FIFO_DEPTH + 1);
    logic [CW-1:0] on_the_way;       // pixels between the walk and the memory
    wire           room = (on_the_way != CW'(FIFO_DEPTH));

    wire signed [15:0] width = $signed({5'd0, dst_w});

    wire walking  = (state == S_SPAN) && more;
    wire outside  = p_dir ? beyond : px[15];
    wire emit     = walking && !outside && room;
    wire advance  = walking && (outside || room);

    always_ff @(posedge clk) begin
        unique case (state)
            S_IDLE: ;
            S_ROW: begin
                visible <= (y < 16'(dst_h));
                product <= 21'(y[9:0]) * 21'(dst_w);
                row_lo  <= y[1:0];
                if (p_dir) begin
                    px   <= x_major - 16'd1;
                    stop <= x_minor[15] ? 16'sd0 : x_minor;
                end else begin
                    px   <= x_major;
                    stop <= ($signed(x_minor) < width) ? x_minor : width;
                end
                if (more_rows) begin
                    rows  <= rows - 16'd1;
                    state <= S_ADDR;
                end else if (!second) begin
                    second <= 1'b1;
                    rows   <= p_rows2;
                end else begin
                    state <= S_IDLE;
                end
            end
            S_ADDR: begin
                at        <= product + 21'(px);        // px sign-extended; adds up to the right pixel
                line_addr <= dst_base + AW'(product);  //   once the walk is on the surface
                left      <= p_dir ? 17'(px) - 17'(stop) + 17'sd1 : 17'(stop) - 17'(px);
                state     <= S_STEP;
            end
            S_STEP: begin
                mem_addr <= line_addr + AW'(px);
                y        <= y + 16'd1;
                more     <= visible && (left > 17'sd0);
                beyond   <= (px >= width);
                state    <= S_SPAN;
            end
            S_SPAN: begin
                if (!more) state <= S_ROW;
                if (advance) begin
                    left <= left - 17'sd1;
                    more <= (left != 17'sd1);
                    if (p_dir) begin
                        px       <= px - 16'sd1;
                        at       <= at - 21'd1;
                        mem_addr <= mem_addr - AW'(1);
                        beyond   <= (px > width);
                    end else begin
                        px       <= px + 16'sd1;
                        at       <= at + 21'd1;
                        mem_addr <= mem_addr + AW'(1);
                    end
                end
            end
            default: state <= S_IDLE;
        endcase

        if (start) begin
            y      <= p_y;
            rows   <= p_rows1;
            second <= 1'b0;
            state  <= S_ROW;
        end

        if (rst) state <= S_IDLE;
    end

    // ---- the values that change across the triangle ---------------------------------
    // Depth has 16 whole bits. Of red, green and blue 8 whole bits are used,
    // so the upper byte of their parameters is left out.
    wire row_begin = (state == S_ROW);
    wire row_next  = (state == S_STEP);

    /* verilator lint_off UNUSEDSIGNAL */
    logic [31:0] z;           // 16.16; the fractions are needed only on the way
    logic [23:0] r, g, b;     // 8.16
    /* verilator lint_on UNUSEDSIGNAL */

    rast_attr #(.W(32)) u_z (
        .clk(clk), .load(start), .start(p_z[31:0]), .per_row(p_z[63:32]), .per_px(p_z[95:64]),
        .dir(p_dir), .row_begin(row_begin), .row_next(row_next), .extra(extra), .advance(advance), .value(z)
    );
    rast_attr #(.W(24)) u_r (
        .clk(clk), .load(start), .start(p_r[23:0]), .per_row(p_r[55:32]), .per_px(p_r[87:64]),
        .dir(p_dir), .row_begin(row_begin), .row_next(row_next), .extra(extra), .advance(advance), .value(r)
    );
    rast_attr #(.W(24)) u_g (
        .clk(clk), .load(start), .start(p_g[23:0]), .per_row(p_g[55:32]), .per_px(p_g[87:64]),
        .dir(p_dir), .row_begin(row_begin), .row_next(row_next), .extra(extra), .advance(advance), .value(g)
    );
    rast_attr #(.W(24)) u_b (
        .clk(clk), .load(start), .start(p_b[23:0]), .per_row(p_b[55:32]), .per_px(p_b[87:64]),
        .dir(p_dir), .row_begin(row_begin), .row_next(row_next), .extra(extra), .advance(advance), .value(b)
    );

    // ---- colour ---------------------------------------------------------------------
    // The dithering pattern: a number 0..15 for each place in a 4x4 square,
    // such that neighbours are far apart in value. Red and blue, which lose
    // three bits, get half of it added (0..7); green, which loses two, a
    // quarter (0..3).
    function automatic logic [3:0] bayer(input logic [1:0] row, input logic [1:0] col);
        unique case ({row, col})
            4'h0: return 4'd0;   4'h1: return 4'd8;   4'h2: return 4'd2;   4'h3: return 4'd10;
            4'h4: return 4'd12;  4'h5: return 4'd4;   4'h6: return 4'd14;  4'h7: return 4'd6;
            4'h8: return 4'd3;   4'h9: return 4'd11;  4'hA: return 4'd1;   4'hB: return 4'd9;
            4'hC: return 4'd15;  4'hD: return 4'd7;   4'hE: return 4'd13;  4'hF: return 4'd5;
        endcase
    endfunction

    // An 8-bit part plus a little, stopping at 255.
    function automatic logic [7:0] plus(input logic [7:0] part, input logic [2:0] little);
        logic [8:0] sum;
        sum = {1'b0, part} + {6'd0, little};
        return sum[8] ? 8'hFF : sum[7:0];
    endfunction

    // The flat colour with 8 bits per part: the upper bits repeated below.
    wire [23:0] flat = {color[15:11], color[15:13], color[10:5], color[10:9], color[4:0], color[4:2]};

    // ---- the pixel pipeline -------------------------------------------------------
    // p0: from the walk.
    logic          v0;
    logic [AW-1:0] m0;
    logic [20:0]   at0;
    logic [15:0]   z0;
    logic [23:0]   c0;    // red, green, blue: 8 bits each
    logic [2:0]    t0;    // half the dithering pattern's number here, or 0

    // p1..p3: waiting for the depth buffer. k: the pixel has a place in it.
    logic           v1, v2, v3;
    logic           k1, k2, k3;
    logic [AW-1:0]  m1, m2, m3;
    logic [DAW-1:0] d1, d2, d3;
    logic [15:0]    z1, z2, z3;
    /* verilator lint_off UNUSEDSIGNAL */
    logic [23:0]    c1;   // with the pattern added; the memory takes the upper bits
    /* verilator lint_on UNUSEDSIGNAL */
    logic [15:0]    c2, c3;

    assign depth_raddr = at0[DAW-1:0];

    wire nearer = k3 && (z3 < depth_rdata);
    wire pass   = !depth_test || nearer;

    // p4
    logic          fifo_in_valid;
    logic [AW-1:0] fifo_in_addr;
    logic [15:0]   fifo_in_color;
    logic          rejected;      // a pixel has just failed the depth test

    always_ff @(posedge clk) begin
        v0  <= emit && !rst;
        m0  <= mem_addr;
        at0 <= at;
        z0  <= z[31:16];
        c0  <= shade ? {r[23:16], g[23:16], b[23:16]} : flat;
        t0  <= dither ? 3'(bayer(row_lo, px[1:0]) >> 1) : 3'd0;

        v1 <= v0 && !rst;
        k1 <= (at0 < 21'(DEPTH_WORDS));
        m1 <= m0;
        d1 <= at0[DAW-1:0];
        z1 <= z0;
        c1 <= {plus(c0[23:16], t0), plus(c0[15:8], {1'b0, t0[2:1]}), plus(c0[7:0], t0)};

        v2 <= v1 && !rst;
        {k2, m2, d2, z2} <= {k1, m1, d1, z1};
        c2 <= {c1[23:19], c1[15:10], c1[7:3]};

        v3 <= v2 && !rst;
        {k3, m3, d3, z3, c3} <= {k2, m2, d2, z2, c2};

        depth_wr      <= v3 && pass && depth_write && k3 && !rst;
        depth_waddr   <= d3;
        depth_wdata   <= z3;
        fifo_in_valid <= v3 && pass && !rst;
        fifo_in_addr  <= m3;
        fifo_in_color <= c3;
        rejected      <= v3 && !pass && !rst;
    end

    // ---- to the memory --------------------------------------------------------------
    /* verilator lint_off PINCONNECTEMPTY */
    fifo_sync #(.WIDTH(AW + 16), .DEPTH(FIFO_DEPTH)) u_fifo (
        .clk      (clk),
        .rst      (rst),
        .in_data  ({fifo_in_addr, fifo_in_color}),
        .in_valid (fifo_in_valid),
        .in_ready (),               // always: see on_the_way
        .out_data ({req_addr, req_wdata}),
        .out_valid(req_valid),
        .out_ready(req_ready)
    );
    /* verilator lint_on PINCONNECTEMPTY */

    wire taken = req_valid && req_ready;

    always_ff @(posedge clk) begin
        if (rst) on_the_way <= '0;
        else     on_the_way <= on_the_way + CW'(emit) - CW'(rejected) - CW'(taken);
    end

    assign working = (state != S_IDLE) || (on_the_way != '0) || depth_wr;
endmodule
