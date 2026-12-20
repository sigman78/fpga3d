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
//   S_ADDR   row * width is there: add the x, for the first pixel's number
//            on the surface. How many pixels the walk has to go.
//   S_STEP   the values (depth, colour) go on to the next row's first pixel.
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
// The pixel pipeline. Its stages never stop, which keeps them simple; there
// is one place in it where pixels can wait, a queue. A pixel is in each
// stage for one clock:
//
//   0       from the walk: its number on the surface (row * width + x, or
//           for a surface in a texture's order the bits of x and y in
//           turn), depth, colour with 8 bits per part. Its S, T and Q (u/w, v/w and 1/w, what is
//           stepped for the texture) go into the division
//   1..19   ... which takes 20 clocks (rtl/rast/rast_persp.sv), and also
//           chooses among the texture's smaller copies ("MIP levels").
//           Everything else about the pixel waits alongside
//   20      u = S / Q and v = T / Q are there, in sixteenths of a texel of
//           the level chosen (less half a texel if the texture is
//           filtered), and how large that level is
//   21      which texel: u and v split into whole part and fraction and
//           wrapped around at the level's size. Into the queue
//   22..23  ... (rtl/rast/rast_queue.sv), in which a pixel stays for these
//           two clocks if nothing is in its way
//   24      out of the queue
//   25      the texel's neighbours to the right and below
//   26      where the four texels are in the memory: for each, the number
//           of its block of 64 words and its place in the block. The
//           texture cache is asked for the four
//   27..28  ... which takes three clocks (rtl/rast/rast_cache.sv)
//   29      the four texels are there, or the cache says that it does not
//           have them all: see below
//   30      the four in order: upper left, upper right, lower left, lower right
//   31      upper two mixed by the fraction of u, lower two the same
//   32      those two mixed by the fraction of v: the texture's colour
//   33      with two levels: mixed with the colour from the other level
//           (see below)
//   34      the pixel's colour times the texture's
//   35      how far it is from the fog's colour, and how much fog there is
//           at the pixel's depth (rtl/rast/rast_fog.sv, which was given the
//           depth in stage 31). The depth buffer is asked for its value
//           (rtl/rast/rast_depth.sv, three clocks)
//   36      the colour moved that much towards the fog's
//   37      the dithering pattern's number added
//   38      cut to the memory's 16 bits. The depth is there: nearer?
//   39      if so, the new depth is written to the depth buffer, and memory
//           address and colour go into a FIFO.
//
// A pixel without texture goes the same way: it asks the cache for nothing,
// and stage 34 passes its colour on as it is. Without fog the amount of fog
// is 0, and stage 36 passes the colour on as it is. Without filtering only the
// upper left texel is asked for, the fractions are zero, and the mix is that
// texel. Without perspective Q is set to 2**28 for every pixel: the division
// is then by 1, and what comes out is the u and v that were stepped. Without
// MIP levels, or with a texture that has none, the level is 0: the texture
// itself.
//
// Two levels ("trilinear": mode bit 10, with MIP levels on and a texture
// that has them). A pixel's texture colour is then a mix of two copies of
// the texture, its own level and the next. The cache gives four texels a
// clock, so such a pixel goes through the pipeline twice, one clock after
// the other: the walk stays at it for two clocks. The first time it takes
// the colour from its own level, and that is as far as it goes: stage 33
// keeps the colour and drops the pixel. The second time it takes the next
// level's, stage 33 mixes the two by how far the pixel is between the
// levels, and that one goes on. Pixels stay in order whatever the cache
// does, so the colour kept is always the one that belongs to the pixel that
// comes next. Such pixels cost two clocks each.
//
// When the cache does not have a texel. A pixel leaves the queue for good
// only when the cache has answered it (stage 29). If the answer is "not
// here", that pixel and those behind it in stages 24 to 29 are dropped from
// the stages, the cache fetches the block from the memory, and the queue
// then gives the same pixels again, starting with the one that missed. The
// stages before the queue know nothing of this and go on: their pixels
// collect in the queue. So pixels stay in order, and the 64 words of a fetch
// cost about as many clocks as they take to read, not a restart of the
// division.
//
// From the FIFO the pixels go out as memory writes, as fast as the memory
// takes them. Since the stages cannot wait, the FIFO must always have room
// for what is on its way: the engine counts the pixels from the walk to
// leaving the FIFO (or failing the depth test, or ending at stage 33), and the walk goes on only
// while that count is below the FIFO's size. The queue is as large, so it
// has room too, whatever waits in it. And the FIFO must be larger than the
// pipeline is long, or the walk would stop with the FIFO empty: 64 places
// for the 40 stages.
//
// Two pixels of the same address are never in the pipeline together (a
// triangle has every pixel once, and the next one starts after this one has
// finished), so a depth is never read while its newer value is on the way.
module rast_engine #(
    parameter int unsigned AW          = 24,
    parameter int unsigned DEPTH_WORDS = 320 * 240,   // size of the depth buffer
    parameter int unsigned DAW         = 17,          // its address width
    parameter int unsigned TB          = 8,           // the largest texture is 2**TB texels a side
    parameter int unsigned BLOCK       = 6,           // the texture cache's blocks are 2**BLOCK words
    parameter int unsigned PARAMS      = 62,
    parameter int unsigned FIFO_DEPTH  = 64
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
    input  logic                 texture,
    input  logic                 filter,
    input  logic                 persp,
    input  logic                 mip,
    input  logic                 trilin,     // with MIP levels: a mix of two levels
    input  logic                 morton,     // the surface is in Morton order
    input  logic                 fog,
    input  logic [15:0]          color,
    input  logic [15:0]          fog_color,
    input  logic                 fog_we,     // one clock: an entry of the fog table (while not `working`)
    input  logic [5:0]           fog_at,
    input  logic [7:0]           fog_value,
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [AW-1:0]        tex_base,   // where the texture is in the memory: a multiple of 2**BLOCK
    /* verilator lint_on UNUSEDSIGNAL */
    input  logic [3:0]           tex_n,      // the texture is 2**tex_n texels a side
    input  logic                 tex_levels, // and its smaller copies follow it
    output logic                 working,
    output logic                 pixel_in,   // one clock: a pixel has left the walk, for the counters
    output logic                 pixel_out,  // one clock: a pixel goes on to the memory

    // To the texture cache (rtl/rast/rast_cache.sv): for each of the four
    // quarters (an address's lowest two bits), whether a word of it is
    // needed, the number of its block and its place in the block.
    output logic                      lk_valid,
    output logic [3:0]                lk_need,
    output logic [3:0][AW-BLOCK-1:0]  lk_block,
    output logic [3:0][BLOCK-3:0]     lk_word,
    input  logic                      lk_hit,     // three clocks later: here they are,
    input  logic [3:0][15:0]          lk_data,
    input  logic                      lk_miss,    //   or not
    input  logic                      cache_busy,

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
    wire [95:0] p_s     = params[16*43 +: 96];  // u and v, or with perspective u/w and v/w
    wire [95:0] p_t     = params[16*49 +: 96];
    wire [95:0] p_q     = params[16*55 +: 96];  // with perspective only: 1/w
    wire [15:0] p_lod   = params[16*61 +: 16];  // with MIP levels only: the level's base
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
    logic [9:0]         row_now;     // the row being walked
    logic [20:0]        product;     // row * width
    logic [20:0]        at;          // row * width + px: the pixel's number on the surface

    localparam int unsigned CW = $clog2(FIFO_DEPTH + 1);
    logic [CW-1:0] on_the_way;       // pixels between the walk and the memory
    wire           room = (on_the_way != CW'(FIFO_DEPTH));

    wire signed [15:0] width = $signed({5'd0, dst_w});

    // With two levels every pixel goes into the pipeline twice: `again`
    // says that it has gone in once, and the walk moves on after the second.
    wire  two = trilin && texture && mip && tex_levels;
    logic again;

    wire walking  = (state == S_SPAN) && more;
    wire outside  = p_dir ? beyond : px[15];
    wire emit     = walking && !outside && room;
    wire advance  = walking && (outside || (room && (!two || again)));

    always_ff @(posedge clk) begin
        unique case (state)
            S_IDLE: ;
            S_ROW: begin
                visible <= (y < 16'(dst_h));
                product <= 21'(y[9:0]) * 21'(dst_w);
                row_now <= y[9:0];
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
                at    <= product + 21'(px);        // px sign-extended; adds up to the right pixel
                                                   //   once the walk is on the surface
                left  <= p_dir ? 17'(px) - 17'(stop) + 17'sd1 : 17'(stop) - 17'(px);
                state <= S_STEP;
            end
            S_STEP: begin
                y      <= y + 16'd1;
                more   <= visible && (left > 17'sd0);
                beyond <= (px >= width);
                state  <= S_SPAN;
            end
            S_SPAN: begin
                if (!more) state <= S_ROW;
                if (advance) begin
                    left <= left - 17'sd1;
                    more <= (left != 17'sd1);
                    if (p_dir) begin
                        px     <= px - 16'sd1;
                        at     <= at - 21'd1;
                        beyond <= (px > width);
                    end else begin
                        px <= px + 16'sd1;
                        at <= at + 21'd1;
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

        if (rst || start) again <= 1'b0;
        else if (emit)    again <= two && !again;
    end

    // ---- the values that change across the triangle ---------------------------------
    // Depth has 16 whole bits. Of red, green and blue 8 whole bits are used,
    // so the upper byte of their parameters is left out. S, T and Q have all
    // 32 bits: unlike a sum, a quotient's lower bits do depend on the upper
    // bits of what went in.
    wire row_begin = (state == S_ROW);
    wire row_next  = (state == S_STEP);

    /* verilator lint_off UNUSEDSIGNAL */
    logic [31:0] z;           // 16.16; the fractions are needed only on the way
    logic [23:0] r, g, b;     // 8.16
    /* verilator lint_on UNUSEDSIGNAL */
    logic [31:0] s, t, q;     // see rtl/rast/rast_persp.sv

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

    rast_attr #(.W(32)) u_s (
        .clk(clk), .load(start), .start(p_s[31:0]), .per_row(p_s[63:32]), .per_px(p_s[95:64]),
        .dir(p_dir), .row_begin(row_begin), .row_next(row_next), .extra(extra), .advance(advance), .value(s)
    );
    rast_attr #(.W(32)) u_t (
        .clk(clk), .load(start), .start(p_t[31:0]), .per_row(p_t[63:32]), .per_px(p_t[95:64]),
        .dir(p_dir), .row_begin(row_begin), .row_next(row_next), .extra(extra), .advance(advance), .value(t)
    );
    rast_attr #(.W(32)) u_q (
        .clk(clk), .load(start), .start(p_q[31:0]), .per_row(p_q[63:32]), .per_px(p_q[95:64]),
        .dir(p_dir), .row_begin(row_begin), .row_next(row_next), .extra(extra), .advance(advance), .value(q)
    );

    // ---- the place in the texture ---------------------------------------------------
    // What goes in while the walk is at a pixel comes out when that pixel
    // is in stage DIV - 1.
    localparam int unsigned DIV = 20;           // clocks the division takes: see rtl/rast/rast_persp.sv
    localparam logic [31:0] Q_ONE = 32'h1000_0000;

    logic [11:0] u_div, v_div;                  // 8 whole bits, 4 of the fraction: texels of the level
    logic [3:0]  level_div;                     // the level: 0 is the texture itself
    logic [3:0]  frac_div;                      // sixteenths of the way to the next level

    rast_persp u_persp (
        .clk  (clk),
        .s    (s),
        .t    (t),
        .q    (persp ? q : Q_ONE),
        .base (p_lod),
        .last ((mip && tex_levels) ? tex_n : 4'd0),
        .up   (again),
        .u    (u_div),
        .v    (v_div),
        .level(level_div),
        .frac (frac_div)
    );

    // ---- small sums ---------------------------------------------------------------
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

    // A 16-bit colour with 8 bits per part: the upper bits repeated below.
    function automatic logic [23:0] wide(input logic [15:0] c);
        return {c[15:11], c[15:13], c[10:5], c[10:9], c[4:0], c[4:2]};
    endfunction

    // A number times a fraction f/16, as four shifted copies added up. (Not
    // written as a multiplication, so that it does not become a multiplier
    // block far from the logic around it: it is small.)
    function automatic logic signed [17:0] times(input logic signed [13:0] d, input logic [3:0] f);
        return (f[0] ? 18'(d)       : 18'sd0) + (f[1] ? 18'(d) <<< 1 : 18'sd0)
             + (f[2] ? 18'(d) <<< 2 : 18'sd0) + (f[3] ? 18'(d) <<< 3 : 18'sd0);
    endfunction

    // Between two 8-bit parts, f/16 of the way from `from` to `to`, in sixteenths: 0..4080.
    /* verilator lint_off UNUSEDSIGNAL */
    function automatic logic [11:0] across(input logic [7:0] from, input logic [7:0] to, input logic [3:0] f);
        logic signed [17:0] sum;
        sum = 18'({from, 4'd0}) + times($signed({6'd0, to}) - $signed({6'd0, from}), f);
        return sum[11:0];
    endfunction

    // The same as an 8-bit part, rounded down: for two levels.
    function automatic logic [7:0] between(input logic [7:0] from, input logic [7:0] to, input logic [3:0] f);
        logic [11:0] sixteenths;
        sixteenths = across(from, to, f);
        return sixteenths[11:4];
    endfunction

    // Between two such results, f/16 of the way, rounded to an 8-bit part.
    function automatic logic [7:0] down(input logic [11:0] from, input logic [11:0] to, input logic [3:0] f);
        logic signed [17:0] sum;
        sum = 18'({from, 4'd0}) + times($signed({2'd0, to}) - $signed({2'd0, from}), f) + 18'sd128;
        return sum[15:8];
    endfunction

    // A texture's part times a colour's, where the colour's 255 stands for 1.
    function automatic logic [7:0] lit(input logic [7:0] part, input logic [7:0] by);
        logic [16:0] times_by;
        times_by = {9'd0, part} * ({9'd0, by} + 17'd1);
        return times_by[15:8];
    endfunction
    /* verilator lint_on UNUSEDSIGNAL */

    // A part moved towards the fog's: `step` is the fog's part less this
    // one, `weight` (0..256) how many 256ths of that way it goes.
    /* verilator lint_off UNUSEDSIGNAL */
    function automatic logic [7:0] towards(input logic [7:0] part, input logic signed [8:0] step,
                                           input logic [8:0] weight);
        logic signed [18:0] share;
        logic signed [10:0] sum;
        share = step * $signed({1'b0, weight});
        sum   = $signed({3'b000, part}) + 11'(share >>> 8);
        return sum[7:0];
    endfunction
    /* verilator lint_on UNUSEDSIGNAL */

    // A pixel's number on a surface in Morton order (mode bit 8): the bits
    // of x and y in turn. It takes the place of row * width + x in all that
    // follows: the memory address, and the place in the depth buffer.
    function automatic logic [19:0] in_turn(input logic [9:0] x, input logic [9:0] row_);
        logic [19:0] number;
        for (int j = 0; j < 10; j++) number[2*j +: 2] = {row_[j], x[j]};
        return number;
    endfunction

    // ---- the pixel pipeline -------------------------------------------------------
    // Names end in the number of the stage the value is in (see the top),
    // and the stages after the division are counted from it.
    localparam int unsigned QIN = DIV + 1;    // 21: the stage that goes into the queue
    localparam int unsigned QO  = DIV + 4;    // 24: out of the queue
    localparam int unsigned HIT = QO + 5;     // 29: the cache's answer
    localparam int unsigned MIX = HIT + 3;    // 32: has the texture's colour, from one level
    localparam int unsigned TEX = MIX + 1;    // 33: has it from both
    localparam int unsigned ASK = TEX + 2;    // 35: asks for the depth
    localparam int unsigned CMP = ASK + 3;    // 38: the depth comparison

    // Up to the queue.
    logic           pv [0:QIN];        // there is a pixel in the stage
    logic [15:0]    pz [0:QIN];        // its depth
    logic [20:0]    pa [0:QIN];        // its number on the surface
    logic [23:0]    pc [0:QIN];        // its own colour: red, green, blue
    logic [2:0]     pt [0:QIN];        // half the dithering pattern's number here, or 0
    logic           ph [0:QIN];        // with two levels: it is here for the first time

    /* verilator lint_off UNUSEDSIGNAL */
    logic [11:0]    uq_20, vq_20;      // u and v: 8 whole bits, 4 of the fraction
    /* verilator lint_on UNUSEDSIGNAL */
    logic [3:0]     k_20;              // the level is 2**k_20 texels a side,
    logic [TB-1:0]  mask_20;           //   and 2**k_20 - 1
    logic [3:0]     k_21;
    logic [3:0]     fl_20, fl_21;      // sixteenths of the way to the next level
    logic [TB-1:0]  u0_21, v0_21;      // the upper left texel
    logic [3:0]     fu_21, fv_21;      // the fractions of u and v

    wire [3:0]      k_div = tex_n - level_div;     // the level is never above tex_n

    // The queue, and what comes out of it.
    localparam int unsigned QW = 16 + 21 + 24 + 3 + 1 + 4 + 4 + 2 * TB + 8;

    logic           v_24;
    logic [15:0]    z_24;
    logic [20:0]    a_24;
    logic [23:0]    c_24;
    logic [2:0]     t_24;
    logic           h_24;
    logic [3:0]     fl_24;
    logic [3:0]     k_24;
    logic [TB-1:0]  u0_24, v0_24;
    logic [3:0]     fu_24, fv_24;

    // After the queue.
    logic           sv [QO+1:CMP];     // there is a pixel in the stage
    logic [15:0]    sz [QO+1:CMP];     // its depth
    logic [20:0]    sa [QO+1:ASK];     // its number on the surface
    logic [23:0]    sc [QO+1:TEX];     // its own colour
    logic           sh [QO+1:MIX];     // with two levels: it is here for the first time
    logic [3:0]     fl [QO+1:MIX];     // sixteenths of the way to the next level
    logic [2:0]     st [QO+1:CMP-2];   // the dithering pattern's
    logic [3:0]     fu [QO+1:HIT+1];   // the fraction of u,
    logic [3:0]     fv [QO+1:HIT+2];   //   and of v
    logic [AW-1:0]  sm [ASK+1:CMP];    // its memory address,
    logic [DAW-1:0] pd [ASK+1:CMP];    //   its place in the depth buffer,
    logic           pk [ASK+1:CMP];    //   if it has one

    logic [3:0]     k_25;              // the level is 2**k_25 texels a side
    logic [TB-1:0]  u0_25, v0_25;      // the upper left texel,
    logic [TB-1:0]  u1_25, v1_25;      //   and its neighbours to the right and below
    logic [3:0]     odd [QO+2:HIT];    // the lowest bits of {v1, v0, u1, u0}: which quarter each texel is in
    logic [15:0]    t00_30, t01_30, t10_30, t11_30;
    logic [11:0]    upper_31 [3];      // the upper two texels mixed, for each part; in sixteenths
    logic [11:0]    lower_31 [3];
    logic [7:0]     tex_32 [3];        // the texture's colour, from one level
    logic [7:0]     own_33 [3];        // with two levels: the colour from the pixel's own level,
    logic           merged;            //   kept while that pixel is dropped
    logic [7:0]     tex_33 [3];        // the texture's colour
    logic [23:0]       c_34, c_35;     // the pixel's colour, lit
    logic signed [8:0] step_35 [3];    // from it to the fog's colour, for each part
    logic [8:0]        fog_35;         // how much of that way it goes: 0..256
    logic [23:0]       c_36;           // in the fog
    /* verilator lint_off UNUSEDSIGNAL */
    logic [23:0]       c_37;           // with the pattern added
    /* verilator lint_on UNUSEDSIGNAL */
    logic [15:0]       c_38;           // as the memory takes it

    wire [23:0]        fog_wide = wide(fog_color);

    rast_fog u_fog (
        .clk   (clk),
        .we    (fog_we),
        .at    (fog_at),
        .value (fog_value),
        .on    (fog),
        .depth (sz[HIT+2]),
        .weight(fog_35)
    );

    rast_queue #(.WIDTH(QW), .DEPTH(FIFO_DEPTH)) u_queue (
        .clk      (clk),
        .rst      (rst),
        .in_valid (pv[QIN]),
        .in_data  ({pz[QIN], pa[QIN], pc[QIN], pt[QIN], ph[QIN], fl_21, k_21, u0_21, v0_21, fu_21, fv_21}),
        .hold     (cache_busy),
        .back     (lk_miss),
        .out_valid(v_24),
        .out_data ({z_24, a_24, c_24, t_24, h_24, fl_24, k_24, u0_24, v0_24, fu_24, fv_24}),
        .done     (sv[HIT] && lk_hit)
    );

    // Where a texel is in the memory, counted from the texture's address
    // (sim/models/raster_model.py, texel_place): in each pair of bits j,
    // below the level's size v's and u's bit j; above it 01 for each larger
    // picture that comes first; 00 in between. (A texture without smaller
    // copies is drawn from level 0 only, which has no larger picture before
    // it: whether there are copies need not be asked here.)
    /* verilator lint_off UNUSEDSIGNAL */
    function automatic logic [2*TB+1:0] place(input logic [3:0] n, input logic [3:0] size,
                                              input logic [TB-1:0] u, input logic [TB-1:0] v);
        logic [TB:0]     ue, ve;
        logic [2*TB+1:0] where;
        ue = {1'b0, u};
        ve = {1'b0, v};
        for (int j = 0; j <= TB; j++) begin
            if (4'(j) < size)                    where[2*j +: 2] = {ve[j], ue[j]};
            else if (4'(j) > size && 4'(j) <= n) where[2*j +: 2] = 2'b01;
            else                                 where[2*j +: 2] = 2'b00;
        end
        return where;
    endfunction
    /* verilator lint_on UNUSEDSIGNAL */

    // Stage 25's four texels, one for each quarter: the one of u0 and u1
    // that has that lowest bit, and the same for v.
    logic [3:0]               need_25;
    logic [3:0][2*TB+1:0]     place_25;
    wire  [TB-1:0]            mask_24 = TB'((9'd1 << k_24) - 9'd1);

    always_comb begin
        for (int qt = 0; qt < 4; qt++) begin
            place_25[qt] = place(tex_n, k_25, (u0_25[0] == qt[0]) ? u0_25 : u1_25, (v0_25[0] == qt[1]) ? v0_25 : v1_25);
        end
        // Without filtering only the upper left texel counts. (In a picture
        // of one texel all four are that one, and so in one block.)
        if (!texture)     need_25 = 4'b0000;
        else if (!filter) need_25 = 4'b0001 << {v0_25[0], u0_25[0]};
        else              need_25 = 4'b1111;
    end

    wire [23:0]     t00 = wide(t00_30);
    wire [23:0]     t01 = wide(t01_30);
    wire [23:0]     t10 = wide(t10_30);
    wire [23:0]     t11 = wide(t11_30);

    assign depth_raddr = sa[ASK][DAW-1:0];

    wire nearer = pk[CMP] && (sz[CMP] < depth_rdata);
    wire pass   = !depth_test || nearer;

    // Stage 39.
    logic          fifo_in_valid;
    logic [AW-1:0] fifo_in_addr;
    logic [15:0]   fifo_in_color;
    logic          rejected;      // a pixel has just failed the depth test

    always_ff @(posedge clk) begin
        // What every stage up to the queue passes on.
        pv[0] <= emit && !rst;
        pz[0] <= z[31:16];
        pa[0] <= morton ? {1'b0, in_turn(px[9:0], row_now)} : at;
        pc[0] <= shade ? {r[23:16], g[23:16], b[23:16]} : wide(color);
        pt[0] <= dither ? 3'(bayer(row_now[1:0], px[1:0]) >> 1) : 3'd0;
        ph[0] <= two && !again;
        for (int i = 1; i <= QIN; i++) begin
            pv[i] <= pv[i-1] && !rst;
            pz[i] <= pz[i-1];
            pa[i] <= pa[i-1];
            pc[i] <= pc[i-1];
            pt[i] <= pt[i-1];
            ph[i] <= ph[i-1];
        end

        // 20: a filtered texel is the mix of those whose *centres* are around
        // the pixel, and a texel's centre is half a texel in from its corner.
        // Half a texel is 8 in the fraction's 4 bits.
        uq_20   <= filter ? u_div - 12'd8 : u_div;
        vq_20   <= filter ? v_div - 12'd8 : v_div;
        k_20    <= k_div;
        fl_20   <= frac_div;
        mask_20 <= TB'((9'd1 << k_div) - 9'd1);

        // 21
        k_21  <= k_20;
        fl_21 <= fl_20;
        u0_21 <= TB'(uq_20[11:4]) & mask_20;
        v0_21 <= TB'(vq_20[11:4]) & mask_20;
        fu_21 <= filter ? uq_20[3:0] : 4'd0;
        fv_21 <= filter ? vq_20[3:0] : 4'd0;

        // After the queue. A miss empties stages 25 to 29: the queue gives
        // those pixels again.
        sv[QO+1] <= v_24 && !lk_miss && !rst;
        sz[QO+1] <= z_24;
        sa[QO+1] <= a_24;
        sc[QO+1] <= c_24;
        st[QO+1] <= t_24;
        sh[QO+1] <= h_24;
        fl[QO+1] <= fl_24;
        fu[QO+1] <= fu_24;
        fv[QO+1] <= fv_24;
        for (int i = QO + 2; i <= CMP; i++) begin
            if (i <= HIT)          sv[i] <= sv[i-1] && !lk_miss && !rst;
            else if (i == HIT + 1) sv[i] <= sv[i-1] && lk_hit && !rst;
            else if (i == TEX)     sv[i] <= sv[i-1] && !sh[MIX] && !rst;   // the first time ends here
            else                   sv[i] <= sv[i-1] && !rst;
            sz[i] <= sz[i-1];
        end
        for (int i = QO + 2; i <= ASK; i++) sa[i] <= sa[i-1];
        for (int i = QO + 2; i <= TEX; i++) sc[i] <= sc[i-1];
        for (int i = QO + 2; i <= MIX; i++) begin
            sh[i] <= sh[i-1];
            fl[i] <= fl[i-1];
        end
        for (int i = QO + 2; i <= CMP - 2; i++) st[i] <= st[i-1];
        for (int i = QO + 2; i <= HIT + 1; i++) fu[i] <= fu[i-1];
        for (int i = QO + 2; i <= HIT + 2; i++) fv[i] <= fv[i-1];
        sm[ASK+1] <= dst_base + AW'(sa[ASK]);
        pd[ASK+1] <= sa[ASK][DAW-1:0];
        pk[ASK+1] <= (sa[ASK] < 21'(DEPTH_WORDS));
        for (int i = ASK + 2; i <= CMP; i++) begin
            sm[i] <= sm[i-1];
            pd[i] <= pd[i-1];
            pk[i] <= pk[i-1];
        end

        // 25
        k_25  <= k_24;
        u0_25 <= u0_24;
        v0_25 <= v0_24;
        u1_25 <= (u0_24 + TB'(1)) & mask_24;
        v1_25 <= (v0_24 + TB'(1)) & mask_24;

        // 26: the cache is asked. (The texture's address has no bits below
        // a block's size, so a texel's place in its block is that of its
        // place in the texture.)
        lk_valid <= sv[QO+1] && !lk_miss && !rst;
        lk_need  <= need_25;
        for (int qt = 0; qt < 4; qt++) begin
            lk_block[qt] <= tex_base[AW-1:BLOCK] + (AW - BLOCK)'(place_25[qt][2*TB+1:BLOCK]);
            lk_word[qt]  <= place_25[qt][BLOCK-1:2];
        end
        odd[QO+2] <= {v1_25[0], v0_25[0], u1_25[0], u0_25[0]};
        for (int i = QO + 3; i <= HIT; i++) odd[i] <= odd[i-1];

        // 30: each texel from the quarter that its lowest bits say.
        t00_30 <= lk_data[{odd[HIT][2], odd[HIT][0]}];
        t01_30 <= lk_data[{odd[HIT][2], odd[HIT][1]}];
        t10_30 <= lk_data[{odd[HIT][3], odd[HIT][0]}];
        t11_30 <= lk_data[{odd[HIT][3], odd[HIT][1]}];

        // 31, 32
        for (int part = 0; part < 3; part++) begin
            upper_31[part] <= across(t00[8*part +: 8], t01[8*part +: 8], fu[HIT+1]);
            lower_31[part] <= across(t10[8*part +: 8], t11[8*part +: 8], fu[HIT+1]);
            tex_32[part]   <= down(upper_31[part], lower_31[part], fv[HIT+2]);
        end

        // 33: with two levels, the pixel that is here for the first time
        // leaves its colour, and the one that is here again is mixed with
        // it: so many sixteenths of the way from that one to its own.
        for (int part = 0; part < 3; part++) begin
            if (sv[MIX] && sh[MIX]) own_33[part] <= tex_32[part];
            tex_33[part] <= two ? between(own_33[part], tex_32[part], fl[MIX]) : tex_32[part];
        end
        merged <= sv[MIX] && sh[MIX] && !rst;

        // 34
        c_34 <= texture ? {lit(tex_33[2], sc[TEX][23:16]), lit(tex_33[1], sc[TEX][15:8]), lit(tex_33[0], sc[TEX][7:0])}
                        : sc[TEX];

        // 35, 36: the fog
        c_35 <= c_34;
        for (int part = 0; part < 3; part++) begin
            step_35[part]      <= $signed({1'b0, fog_wide[8*part +: 8]}) - $signed({1'b0, c_34[8*part +: 8]});
            c_36[8*part +: 8]  <= towards(c_35[8*part +: 8], step_35[part], fog_35);
        end

        // 37, 38
        c_37 <= {plus(c_36[23:16], st[CMP-2]), plus(c_36[15:8], {1'b0, st[CMP-2][2:1]}), plus(c_36[7:0], st[CMP-2])};
        c_38 <= {c_37[23:19], c_37[15:10], c_37[7:3]};

        // 39
        depth_wr      <= sv[CMP] && pass && depth_write && pk[CMP] && !rst;
        depth_waddr   <= pd[CMP];
        depth_wdata   <= sz[CMP];
        fifo_in_valid <= sv[CMP] && pass && !rst;
        fifo_in_addr  <= sm[CMP];
        fifo_in_color <= c_38;
        rejected      <= sv[CMP] && !pass && !rst;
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
        else     on_the_way <= on_the_way + CW'(emit) - CW'(rejected) - CW'(merged) - CW'(taken);
    end

    assign working = (state != S_IDLE) || (on_the_way != '0) || depth_wr;

    // For the counters (rtl/rast/rast_regs.sv): both are flip-flops.
    assign pixel_in  = pv[0] && !ph[0];
    assign pixel_out = fifo_in_valid;
endmodule
