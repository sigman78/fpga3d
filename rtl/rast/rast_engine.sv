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
//            on the surface. How many pixels the walk has to go. The
//            interpolants (depth, colour) go a row down,
//   S_STEP   and a pixel to the right if the long edge took its extra one:
//            they are at the next row's first pixel.
//   S_SPAN   walk along the row, one pixel a clock: to the right if the long
//            edge is the left one, else to the left.
//
// The walk. Pixels are drawn inside a rectangle of the surface (`clip_`:
// all of it, or what the scissor rectangle leaves of it), and "outside"
// below means outside of that.
// The walk starts at the long edge even if that is outside:
// pixels outside are stepped through without drawing, they only move the
// interpolants along. Every other pixel goes to the depth test. The
// walk waits when too many pixels are there. Whether there is a pixel
// left to do is kept in a flip-flop (`more`), next to a count of them, and so
// is whether the pixel is outside: each clock's decisions start from
// flip-flops and not from a comparison of two 16-bit numbers.
//
// The depth test. It comes first, so that a hidden pixel costs the walk's one
// clock and nothing else: no visit to a texture (a pixel has up to four, see
// below) and no texels from the memory. Five stages, which never stop:
//
//   F1      from the walk: the pixel's number on the surface (row * width +
//           x, or for a surface in Morton order the bits of x and y in turn)
//           and its depth. The depth buffer is asked for its value there
//           (rtl/rast/rast_depth.sv, three clocks)
//   F2, F3  (wait for it)
//   F4      it is there: does the pixel pass?
//   F5      if so, it goes into a FIFO with its interpolants, which have
//           waited alongside
//
// The new depth is written much later, at the end of the pipeline below, when
// the pixel has passed the alpha test as well. Reading early and writing late
// is allowed because no two pixels of one place are ever in here together (see the end of this text).
//
// Out of that FIFO, `ahead`, pixels go into the pipeline, once for each
// visit. So the walk can be up to AHEAD pixels in front of the visits: while
// a pixel takes its two or more clocks, the walk passes over hidden pixels and
// begins new rows, and that then costs nothing.
//
// The pixel pipeline. Its stages never stop, which keeps them simple; there
// is one place in it where pixels can wait, a queue. A pixel is in each
// stage for one clock:
//
//   0       out of the FIFO. Its S, T and Q (u/w, v/w and
//           1/w, the interpolants for the texture coordinates) go into the
//           division
//   1..19   ... which takes 20 clocks (rtl/rast/rast_persp.sv), and also
//           chooses among the texture's mip levels.
//           Beside it the pixel's own colour: divided by the same Q with
//           colour in perspective, else as it is
//           (rtl/rast/rast_persp_color.sv, 22 clocks: it is there in stage 21).
//           Everything else about the pixel waits alongside, in a
//           small memory (rtl/common/delay_line.sv)
//   20      u = S / Q and v = T / Q are there, in sixteenths of a texel of
//           the level chosen (less half a texel if the texture is
//           filtered), and how large that level is
//   21      which texel: u and v split into whole part and fraction and
//           wrapped around at the level's width and height. Into the queue
//   22..23  ... (rtl/rast/rast_queue.sv), in which a pixel stays for these
//           two clocks if nothing is in its way
//   24      out of the queue
//   25      the texel's neighbours to the right and below, and each one's
//           bits where they go in a texel's place in the level; where the
//           level begins
//   26      where the four texels are in the memory: for each, the number
//           of its block of 64 words and its place in the block. The
//           texture cache is asked for the four
//   27..28  ... which takes three clocks (rtl/rast/rast_cache.sv)
//   29      the four texels are there, or the cache says that it does not
//           have them all: see below
//   30      the four in order: upper left, upper right, lower left, lower
//           right; each widened to 8 bits a part as the texture's format
//           says: red, green, blue and alpha (255 if the format has none)
//   31      bilinear filtering: the upper two mixed by the fraction of u,
//           the lower two the same
//   32      those two mixed by the fraction of v: the texture's colour and
//           alpha
//   33      with trilinear filtering: mixed with the colour and alpha from
//           the other level (see below)
//   34..36  with two textures (see below): the two colours combined into
//           one, by the combine mode: what is multiplied, the product, and
//           the sum with what is added to it
//   37..39  the texture's colour combined with the pixel's own, by the colour
//           combine mode (see below): what is multiplied, the product, and
//           the sum with what is added to it. Beside it the pixel's alpha:
//           its own times the texture's. (Its own is the constant alpha,
//           with vertex alpha times the vertices', in stages 35 and 36)
//   40      how far it is from the fog's colour, and how much fog there is
//           at the pixel's depth (rtl/rast/rast_fog.sv, which was given the
//           depth in stage 36). Does the alpha pass the alpha test?
//   41      the colour moved that much towards the fog's
//   42      if it passed the alpha test, its depth is written
//           to the depth buffer, and the pixel goes into a FIFO: memory
//           address, colour (still 8 bits a part), alpha, and the dithering
//           pattern's number for its place.
//
// A pixel without texture goes the same way: it asks the cache for nothing,
// and stages 34 to 39 pass its colour on as it is, and its own alpha. Without fog the amount of fog
// is 0, and stage 41 passes the colour on as it is. Without bilinear
// filtering only the upper left texel is asked for, the fractions are zero,
// and the result is that texel. Without perspective Q is set to 2**28 for
// every pixel: the division is then by 1, and what comes out is the u and v
// that were interpolated. Without mip levels, or with a texture that has
// none, the level is 0: the texture itself.
//
// The combine mode of two textures (`tex2_combine`) is the same kind of sum,
// with f a part of the first texture's colour, s of the second's, and w the
// alpha that they are mixed by, 0 to 256:
//
//                    term    weight   base
//   modulate, 2x     f       s + 1    0
//   add              s       256      f
//   add signed       s       256      f - 128
//   mix              s - f   w        f
//   one texture      (any)   0        its own
//
// The colour combine mode (`color_combine`, RAST_COMBINE). With t a part of the
// texture's colour, c the same of the pixel's own and a the texture's
// alpha, 0 to 256, every mode is one sum, base + term * weight / 256, stopped
// at 0 and 255:
//
//                    term    weight   base
//   modulate         t       c + 1    0
//   modulate 2x      t       c + 1    0         and twice the product
//   add              t       256      c
//   add signed       t       256      c - 128
//   decal            t - c   a        c
//   without texture  (any)   0        c
//
// So everything that is chosen is chosen in front of the multiplier (stage
// 37), and behind it there is a sum and nothing else to decide but the
// factor 2. The same for the alpha: one that is left out is 255 in front of
// the product.
//
// Trilinear filtering (mode bit 10, with mip levels on and a texture that
// has them). A pixel's texture colour is then the weighted mean of two MIP
// levels of the texture, its own level and the next. The cache gives four
// texels a clock, so such a pixel goes through the pipeline twice, one clock
// after the other: it stays at the head of `ahead` for two clocks. The first time it
// takes the colour from its own level, and that is as far as it goes: stage
// 33 keeps the colour and drops the pixel. The second time it takes the next
// level's, stage 33 mixes the two by how far the pixel is between the
// levels, and that one goes on. Pixels stay in order whatever the cache
// does, so the colour kept is always the one that belongs to the pixel that
// comes next. Such pixels cost two clocks each.
//
// Two textures (`two_tex`, with texture). A pixel then has a colour from
// each of two textures, combined into one. There is still one way to the
// texels, so the pixel goes through once more, after its visit or its two
// for the first texture: a visit for the second texture (`second`), or two if that
// has trilinear filtering, which work as the first one's two do. It
// divides S2 and T2, and what is said about a texture (its address, sizes,
// format, filtering, clamping) is chosen for each visit where it is used,
// out of registers a stage before. The second texture's mip level goes by a
// triangle LOD of its own. The first texture's last visit ends after
// stage 33, where its colour and alpha are kept; the second texture's is
// combined with them in stages 34 to 36 and goes on. (That it belongs to
// them is as for trilinear filtering.) So a pixel costs two clocks, and one more
// for each of the two with trilinear filtering. With it on the second texture two visits can
// end in one clock: the first texture's last, after stage 33, and the
// second's own level's behind it, at stage 33. The texture cache is split between the two
// meanwhile: `lk_top` says for each word in which half its block has its place.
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
// From the FIFO the pixels go on to rtl/rast/rast_blend.sv, which blends
// them with what is in the memory if that is wanted, dithers, cuts the
// colour to the memory's 16 bits and writes them, as fast as the memory
// takes them. Since the stages cannot wait, the FIFO must always have room
// for what is on its way: the engine counts the visits from stage 0 to
// leaving the FIFO (or failing the alpha test, or ending at stage 33 or after it), and the next is made only
// while that count is below the FIFO's size. The queue is as large, so it
// has room too, whatever waits in it. And the FIFO must be larger than the
// pipeline is long, or the visits would stop with the FIFO empty: 64 places
// for the 43 stages. (`ahead` has a count of its own in the same way, from the
// walk to the last visit or to failing the depth test: `in_front`.)
//
// Two pixels of the same address are never in the engine together (a
// triangle has every pixel once, and the next one starts after this one has
// finished), so a depth is never read while its newer value is on the way.
// (That, and the FIFOs' room, are checked in every simulation: see the end
// of this file.)
module rast_engine #(
    parameter int unsigned AW          = 24,
    parameter int unsigned DEPTH_WORDS = 320 * 240,   // size of the depth buffer
    parameter int unsigned DAW         = 17,          // its address width
    parameter int unsigned TB          = 8,           // the largest texture is 2**TB texels a side
    parameter int unsigned BLOCK       = 6,           // the texture cache's blocks are 2**BLOCK words
    parameter int unsigned SETS        = 10,          //   and it keeps 2**SETS of them
    parameter int unsigned PARAMS      = 80,
    parameter int unsigned FIFO_DEPTH  = 64,
    parameter int unsigned AHEAD       = 16       // pixels that the walk may be in front of the visits: a power of two, more than
                                                  //   the 8 clocks there and back, or the walk is slower than a pixel a clock
) (
    input  logic                 clk,
    input  logic                 rst,        // synchronous, active high

    input  logic                 start,      // one clock: draw the triangle in `params`
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [16*PARAMS-1:0] params,     // looked at in the clock of `start` only: the next triangle's may follow at once
    /* verilator lint_on UNUSEDSIGNAL */
    input  logic [AW-1:0]        dst_base,   // the settings, from here on, must not change while `working`
    input  logic [10:0]          dst_w,
    input  logic [10:0]          clip_x0,    // where pixels are drawn: columns clip_x0 to clip_x1 - 1 and
    input  logic [10:0]          clip_x1,    //   rows clip_y0 to clip_y1 - 1. The scissor rectangle as far
    input  logic [10:0]          clip_y0,    //   as it is on the surface: clip_x1 is at most dst_w, and
    input  logic [10:0]          clip_y1,    //   clip_y1 at most dst_h
    input  logic [3:0]           dst_turns,  // in Morton order: the bits that x and y take turns for
    input  logic                 depth_test,
    input  logic                 depth_write,
    input  logic [2:0]           depth_func,  // a pixel passes if its depth is [0] less than,
                                              //   [1] equal to, [2] greater than the buffer's
    input  logic                 depth_only,  // a pixel that passes writes its depth, not its colour
    input  logic [7:0]           alpha,       // the constant alpha: a pixel's alpha is this times its texture's
    input  logic [2:0]           alpha_func,  // a pixel is drawn only if its alpha is [0] less than,
    input  logic [7:0]           alpha_ref,   //   [1] equal to, [2] greater than this
    input  logic                 shade,
    input  logic                 vtx_alpha,   // the triangle has an alpha interpolated from its vertices
    input  logic                 persp_color, // its colour, and that alpha, are in perspective
    input  logic                 dither,
    input  logic                 texture,
    input  logic                 filter,
    input  logic                 persp,
    input  logic                 mip,
    input  logic                 trilin,     // with mip levels: trilinear filtering
    input  logic                 lod_fixed,  // with mip levels: every pixel's LOD is
    input  logic signed [11:0]   tex_lod,    //   this, in sixteenths of a level
    input  logic                 lod2_fixed, // the same for the second texture
    input  logic signed [11:0]   tex2_lod,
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
    input  logic [3:0]           tex_nu,     // the texture is 2**tex_nu texels wide
    input  logic [3:0]           tex_nv,     //   and 2**tex_nv high,
    input  logic                 tex_levels, //   and its mip levels follow it
    input  logic [1:0]           tex_format, // its texels: 0 RGB565, 1 ARGB1555, 2 or 3 ARGB4444
    input  logic [1:0]           tex_clamp,  // [0] u is clamped at the texture's edges, not wrapped around; [1] v
    input  logic                 two_tex,    // with `texture`: a pixel has a second texture too,
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [AW-1:0]        tex2_base,  //   of which all this is said as of the first
    /* verilator lint_on UNUSEDSIGNAL */
    input  logic [3:0]           tex2_nu,
    input  logic [3:0]           tex2_nv,
    input  logic [1:0]           tex2_format,
    input  logic [1:0]           tex2_clamp,
    input  logic                 tex2_filter,
    input  logic                 tex2_levels, // with `mip`: it has its mip levels,
    input  logic                 tex2_trilin, //   and trilinear filtering
    input  logic [15:0]          second_lod,  // its triangle LOD (the first one's is in `params`)
    input  logic [2:0]           tex2_combine, // how the two make one colour: 0 their product, 1 twice that, 2 their sum,
                                               //   3 that less 128, 4 mixed by the vertices' alpha, 5 by the second one's; 6, 7: as those
    input  logic [2:0]           color_combine, // the colour combine mode: 0 modulate, 1 modulate 2x, 2 add, 3 add signed, 4 to 7 decal
    input  logic                 no_tex_alpha,  // the texture's alpha is not a factor of the pixel's alpha,
    input  logic                 no_vtx_alpha,  //   nor is the vertices'
    output logic                 working,
    output logic                 pixel_in,   // one clock: a pixel has left the walk, for the counters
    output logic                 pixel_out,  // one clock: a pixel goes on to the memory

    // To the texture cache (rtl/rast/rast_cache.sv): for each of the four
    // quarters (an address's lowest two bits), whether a word of it is
    // needed, the number of its block, the top bit of that block's place in
    // the cache, and the word's place in the block.
    output logic                      lk_valid,
    output logic [3:0]                lk_need,
    output logic [3:0][AW-BLOCK-1:0]  lk_block,
    output logic [3:0]                lk_top,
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

    output logic                 req_valid,     // a pixel for the memory (rtl/rast/rast_blend.sv)
    input  logic                 req_ready,
    output logic [AW-1:0]        req_addr,
    output logic [23:0]          req_color,     // red, green, blue
    output logic [7:0]           req_alpha,     // how much of it, for blending
    output logic [2:0]           req_dither     // the dithering pattern's number there, or 0
);
    // ---- the parameter words (see rtl/rast/rast_regs.sv) ------------------------
    // (Plain slices of `params`, not a function that picks word k: such a
    // function would read `params` without having it among its arguments,
    // and a simulator need not notice then when the result changes.)
    //
    // While this triangle is drawn, triangle setup writes the next one's
    // words into `params`. So what is needed after the clock of `start` is
    // kept here, in `held`: the steps, the gradients, the second short edge. What
    // the first row begins with goes straight from `params` to where it is
    // counted on, in that clock. (Of `held` only what is used becomes flip-flops.)
    /* verilator lint_off UNUSEDSIGNAL */
    logic [16*PARAMS-1:0] held;
    always_ff @(posedge clk) if (start) held <= params;

    // With `start` only:
    wire [15:0] p_y       = params[16*1  +: 16];
    wire [15:0] p_rows1   = params[16*2  +: 16];
    wire [47:0] p_major_0 = params[16*4  +: 48];  // x, step, e: 16 bits each, x lowest
    wire [47:0] p_min1_0  = params[16*9  +: 48];
    // From the clock after `start` on, until the next one:
    wire        p_dir   = held[0];              // the long edge is the right one: walk to the left
    wire [15:0] p_rows2 = held[16*3  +: 16];
    wire [79:0] p_major = held[16*4  +: 80];    // x, step, e, n, d: 16 bits each, x lowest
    wire [79:0] p_min1  = held[16*9  +: 80];
    wire [79:0] p_min2  = held[16*14 +: 80];
    wire [15:0] p_lod   = held[16*61 +: 16];    // with mip levels only: the triangle LOD
    // The attributes: their start values with `start`, on top of that in 32 bits
    // each what is for afterwards, the gradient per row and the gradient per pixel.
    wire [95:0] p_z     = {held[16*21 +: 64], params[16*19 +: 32]};
    wire [95:0] p_r     = {held[16*27 +: 64], params[16*25 +: 32]};
    wire [95:0] p_g     = {held[16*33 +: 64], params[16*31 +: 32]};
    wire [95:0] p_b     = {held[16*39 +: 64], params[16*37 +: 32]};
    wire [95:0] p_s     = {held[16*45 +: 64], params[16*43 +: 32]};     // u and v, or with perspective u/w and v/w
    wire [95:0] p_t     = {held[16*51 +: 64], params[16*49 +: 32]};
    wire [95:0] p_q     = {held[16*57 +: 64], params[16*55 +: 32]};     // with perspective only: 1/w
    wire [95:0] p_s2    = {held[16*64 +: 64], params[16*62 +: 32]};     // with two textures only: u2 and v2, or u2/w and v2/w
    wire [95:0] p_t2    = {held[16*70 +: 64], params[16*68 +: 32]};
    wire [95:0] p_a     = {held[16*76 +: 64], params[16*74 +: 32]};     // with vertex alpha only
    /* verilator lint_on UNUSEDSIGNAL */

    // ---- rows -----------------------------------------------------------------
    typedef enum logic [2:0] {S_IDLE, S_ROW, S_ADDR, S_STEP, S_SPAN} state_t;
    state_t state;

    logic [15:0] y;           // this row
    logic [15:0] rows;        // rows still to do along this short edge, this one included
    logic        second_edge;      // it is the second short edge

    wire         more_rows = (rows != 16'd0);
    wire         edge_go   = (state == S_ROW) && more_rows;
    wire         change    = (state == S_ROW) && !more_rows && !second_edge;   // on to the second short edge

    /* verilator lint_off UNUSEDSIGNAL */
    wire [79:0]  p_minor = second_edge ? p_min2 : p_min1;   // of this, the step
    /* verilator lint_on UNUSEDSIGNAL */

    logic [15:0] x_major, x_minor;
    logic        extra;       // the long edge has taken its extra pixel

    /* verilator lint_off PINCONNECTEMPTY */
    rast_edge u_major (
        .clk(clk), .rst(rst),
        .load(start), .x0(p_major_0[15:0]), .e0(p_major_0[47:32]),
        .go(edge_go), .step(p_major[31:16]), .n(p_major[63:48]), .d(p_major[79:64]),
        .x(x_major), .e(), .extra(extra)
    );

    rast_edge u_minor (
        .clk(clk), .rst(rst),
        .load(start || change),
        .x0(change ? p_min2[15:0]  : p_min1_0[15:0]),
        .e0(change ? p_min2[47:32] : p_min1_0[47:32]),
        .go(edge_go), .step(p_minor[31:16]), .n(p_minor[63:48]), .d(p_minor[79:64]),
        .x(x_minor), .e(), .extra()
    );
    /* verilator lint_on PINCONNECTEMPTY */

    // ---- the walk along a row ---------------------------------------------------
    logic               visible;     // the row is one of those that are drawn
    logic signed [15:0] px;          // the pixel the walk is at
    logic signed [15:0] stop;        // where the walk ends: walking right, the first pixel not
                                     //   to draw; walking left, the last one to draw
    logic signed [16:0] left;        // pixels still to walk, this one included (negative: none)
    logic               more;        // there are any
    logic               beyond;      // walking left: the pixel is right of what is drawn
    logic               early;       // walking right: it is left of it
    logic [9:0]         row_now;     // the row being walked
    logic [20:0]        product;     // row * width
    logic [20:0]        at;          // row * width + px: the pixel's number on the surface

    localparam int unsigned CW = $clog2(FIFO_DEPTH + 1);
    logic [CW-1:0] on_the_way;       // visits between stage 0 and the memory
    wire           room = !on_the_way[CW-1];     // (it is FIFO_DEPTH, a power of two, at most)

    localparam int unsigned FW = $clog2(AHEAD + 1);
    logic [FW-1:0] in_front;         // pixels between the walk and their last visit
    wire           front_room = !in_front[FW-1];

    wire signed [15:0] x_from = $signed({5'd0, clip_x0});     // the first column that is drawn
    wire signed [15:0] x_to   = $signed({5'd0, clip_x1});     // the first after the last

    wire walking  = (state == S_SPAN) && more;
    wire outside  = p_dir ? beyond : early;
    wire emit     = walking && !outside && front_room;
    wire advance  = walking && (outside || front_room);

    always_ff @(posedge clk) begin
        unique case (state)
            S_IDLE: ;
            S_ROW: begin
                visible <= (y >= 16'(clip_y0)) && (y < 16'(clip_y1));
                product <= 21'(y[9:0]) * 21'(dst_w);
                row_now <= y[9:0];
                if (p_dir) begin
                    px   <= x_major - 16'd1;
                    stop <= ($signed(x_minor) < x_from) ? x_from : x_minor;
                end else begin
                    px   <= x_major;
                    stop <= ($signed(x_minor) < x_to) ? x_minor : x_to;
                end
                if (more_rows) begin
                    rows  <= rows - 16'd1;
                    state <= S_ADDR;
                end else if (!second_edge) begin
                    second_edge <= 1'b1;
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
                beyond <= (px >= x_to);
                early  <= (px < x_from);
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
                        beyond <= (px > x_to);
                    end else begin
                        px <= px + 16'sd1;
                        at <= at + 21'd1;
                        early  <= (px + 16'sd1 < x_from);
                    end
                end
            end
            default: state <= S_IDLE;
        endcase

        if (start) begin
            y      <= p_y;
            rows   <= p_rows1;
            second_edge <= 1'b0;
            state  <= S_ROW;
        end

        if (rst) state <= S_IDLE;
    end

    // ---- the interpolants: the attributes across the triangle -----------------------
    // Depth has 16 whole bits. S, T and Q have all 32 bits, and so have red,
    // green, blue and alpha, for colour in perspective: unlike a sum, a
    // quotient's lower bits do depend on the upper bits of what went in.
    // (Of a linear colour 8 whole bits are used, and the upper byte is not looked at.)
    wire row_begin = (state == S_ROW);
    wire row_add   = (state == S_ADDR);
    wire row_next  = (state == S_STEP);

    /* verilator lint_off UNUSEDSIGNAL */
    logic [31:0] z;           // 16.16; the fractions are needed only on the way
    /* verilator lint_on UNUSEDSIGNAL */
    logic [31:0] r, g, b, a;  // 8.16, or in perspective: see rtl/rast/rast_persp_color.sv
    logic [31:0] s, t, q;     // see rtl/rast/rast_persp.sv
    logic [31:0] s2, t2;      // the second texture's

    rast_attr #(.W(32)) u_z (
        .clk(clk), .load(start), .start(p_z[31:0]), .per_row(p_z[63:32]), .per_px(p_z[95:64]),
        .dir(p_dir), .row_begin(row_begin), .row_add(row_add), .row_next(row_next), .extra(extra), .advance(advance), .value(z)
    );
    rast_attr #(.W(32)) u_r (
        .clk(clk), .load(start), .start(p_r[31:0]), .per_row(p_r[63:32]), .per_px(p_r[95:64]),
        .dir(p_dir), .row_begin(row_begin), .row_add(row_add), .row_next(row_next), .extra(extra), .advance(advance), .value(r)
    );
    rast_attr #(.W(32)) u_g (
        .clk(clk), .load(start), .start(p_g[31:0]), .per_row(p_g[63:32]), .per_px(p_g[95:64]),
        .dir(p_dir), .row_begin(row_begin), .row_add(row_add), .row_next(row_next), .extra(extra), .advance(advance), .value(g)
    );
    rast_attr #(.W(32)) u_b (
        .clk(clk), .load(start), .start(p_b[31:0]), .per_row(p_b[63:32]), .per_px(p_b[95:64]),
        .dir(p_dir), .row_begin(row_begin), .row_add(row_add), .row_next(row_next), .extra(extra), .advance(advance), .value(b)
    );
    rast_attr #(.W(32)) u_a (
        .clk(clk), .load(start), .start(p_a[31:0]), .per_row(p_a[63:32]), .per_px(p_a[95:64]),
        .dir(p_dir), .row_begin(row_begin), .row_add(row_add), .row_next(row_next), .extra(extra), .advance(advance), .value(a)
    );

    rast_attr #(.W(32)) u_s (
        .clk(clk), .load(start), .start(p_s[31:0]), .per_row(p_s[63:32]), .per_px(p_s[95:64]),
        .dir(p_dir), .row_begin(row_begin), .row_add(row_add), .row_next(row_next), .extra(extra), .advance(advance), .value(s)
    );
    rast_attr #(.W(32)) u_t (
        .clk(clk), .load(start), .start(p_t[31:0]), .per_row(p_t[63:32]), .per_px(p_t[95:64]),
        .dir(p_dir), .row_begin(row_begin), .row_add(row_add), .row_next(row_next), .extra(extra), .advance(advance), .value(t)
    );
    rast_attr #(.W(32)) u_s2 (
        .clk(clk), .load(start), .start(p_s2[31:0]), .per_row(p_s2[63:32]), .per_px(p_s2[95:64]),
        .dir(p_dir), .row_begin(row_begin), .row_add(row_add), .row_next(row_next), .extra(extra), .advance(advance), .value(s2)
    );
    rast_attr #(.W(32)) u_t2 (
        .clk(clk), .load(start), .start(p_t2[31:0]), .per_row(p_t2[63:32]), .per_px(p_t2[95:64]),
        .dir(p_dir), .row_begin(row_begin), .row_add(row_add), .row_next(row_next), .extra(extra), .advance(advance), .value(t2)
    );
    rast_attr #(.W(32)) u_q (
        .clk(clk), .load(start), .start(p_q[31:0]), .per_row(p_q[63:32]), .per_px(p_q[95:64]),
        .dir(p_dir), .row_begin(row_begin), .row_add(row_add), .row_next(row_next), .extra(extra), .advance(advance), .value(q)
    );

    // ---- the depth test ---------------------------------------------------------------
    // Stages F1 to F5 (see the top): the index is the stage's number.
    localparam int unsigned IW = 16 + 21 + 3 + 9 * 32;     // what goes on of a pixel

    logic           dv [1:4];          // there is a pixel in the stage
    logic [15:0]    dz [1:4];          // its depth
    logic [20:0]    da_1;              // its number on the surface
    logic           dk [2:4];          // it has a place in the depth buffer
    logic           passed, hidden;    // F5: there is one, and it goes on, or not
    logic [IW-1:0]  word_5;            // what goes on of it

    // Number and dithering as the walk is at the pixel.
    wire [20:0] number_0 = morton ? {1'b0, in_turn(px[9:0], row_now, dst_turns)} : at;
    wire [2:0]  dots   = dither ? 3'(bayer(row_now[1:0], px[1:0]) >> 1) : 3'd0;

    assign depth_raddr = da_1[DAW-1:0];

    // The depth compare function: one bit for each way the comparison can
    // come out. (A pixel beyond the depth buffer has nothing to be compared
    // with, and does not pass whatever the function is.)
    wire z_less  = dz[4] < depth_rdata;
    wire z_equal = dz[4] == depth_rdata;
    wire z_pass  = (depth_func[0] && z_less) || (depth_func[1] && z_equal) || (depth_func[2] && !z_less && !z_equal);
    wire d_pass  = !depth_test || (dk[4] && z_pass);

    always_ff @(posedge clk) begin
        dv[1] <= emit && !rst;
        dz[1] <= z[31:16];
        da_1  <= number_0;
        for (int i = 2; i <= 4; i++) begin
            dv[i] <= dv[i-1] && !rst;
            dz[i] <= dz[i-1];
        end
        dk[2]  <= (da_1 < 21'(DEPTH_WORDS));
        dk[3]  <= dk[2];
        dk[4]  <= dk[3];
        passed <= dv[4] && d_pass && !rst;
        hidden <= dv[4] && !d_pass && !rst;
    end

    // Given to it as the walk is at the pixel, out of it in F5.
    delay_line #(.WIDTH(IW), .DELAY(5)) u_front (
        .clk,
        .in ({z[31:16], number_0, dots, r, g, b, a, s, t, q, s2, t2}),
        .out(word_5)
    );

    // ---- the visits -------------------------------------------------------------------
    // The pixel whose turn it is, out of the FIFO: names end in `_v`.
    logic           valid_v;
    logic [15:0]    z_v;
    logic [20:0]    at_v;
    logic [2:0]     dots_v;
    logic [31:0]    r_v, g_v, b_v, a_v, s_v, t_v, q_v, s2_v, t2_v;

    /* verilator lint_off UNUSEDSIGNAL */
    logic ahead_ready;                 // always high (see in_front): looked at by the check below only
    /* verilator lint_on UNUSEDSIGNAL */

    // How often a pixel goes into the pipeline: once; once more, with `up`,
    // for the next mip level with trilinear filtering; and with `second` once
    // or twice more, for the second texture. The next pixel's turn is after the last.
    // (Which of these a triangle needs is in registers here: the mode's bits come from the register
    // block, and in front of the FIFO's read address they were the slowest path. The mode is
    // written while nothing is drawn, so they are steady long before the first visit.)
    logic levels2, duo, second2;     // (`second2` is `levels2` for the second texture)
    always_ff @(posedge clk) begin
        levels2 <= trilin && texture && mip && tex_levels;
        duo     <= two_tex && texture;
        second2 <= tex2_trilin && two_tex && texture && mip && tex2_levels;
    end
    logic up, second;                // which visit is next: neither, for the first
    wire  to_up     = (second ? second2 : levels2) && !up;
    wire  to_second = duo && !second && !to_up;
    wire  last_visit = !to_up && !to_second;

    wire  visit = valid_v && room;

    fifo_sync #(.WIDTH(IW), .DEPTH(AHEAD), .STYLE("distributed")) u_ahead (
        .clk      (clk),
        .rst      (rst),
        .in_data  (word_5),
        .in_valid (passed),
        .in_ready (ahead_ready),
        .out_data ({z_v, at_v, dots_v, r_v, g_v, b_v, a_v, s_v, t_v, q_v, s2_v, t2_v}),
        .out_valid(valid_v),
        .out_ready(room && last_visit)
    );

    always_ff @(posedge clk) begin
        if (rst)        {up, second} <= 2'b00;
        else if (visit) {up, second} <= {to_up, to_second || (second && to_up)};

        if (rst) in_front <= '0;
        else     in_front <= in_front + FW'(emit) - FW'(hidden) - FW'(visit && last_visit);
    end

    // ---- the texture coordinates ----------------------------------------------------
    // What goes in with a pixel's visit comes out when that visit
    // is in stage DIV - 1.
    localparam int unsigned DIV = 20;           // clocks the division takes: see rtl/rast/rast_persp.sv
    localparam logic [31:0] Q_ONE = 32'h1000_0000;

    logic signed [19:0] u_div, v_div;           // texels of the level: 16 whole bits with the sign, 4 of the fraction
    logic [3:0]  level_div;                     // the level: 0 is the texture itself
    logic [3:0]  frac_div;                      // sixteenths of the way to the next level
    logic [4:0]  zeros_div;                     // what the pixel's colour is divided with: see below
    logic [16:0] recip_div;

    // What the level is chosen by, for each texture, in registers here: they
    // come from the register block and from `held`, and do not change while a triangle is drawn.
    logic [15:0] base_one, base_two;            // the triangle LOD or the fixed level
    logic        fixed_one, fixed_two;
    logic [3:0]  last_one, last_two;            // the last level

    always_ff @(posedge clk) begin
        base_one  <= lod_fixed  ? 16'(tex_lod)  : p_lod;
        base_two  <= lod2_fixed ? 16'(tex2_lod) : second_lod;
        fixed_one <= lod_fixed;
        fixed_two <= lod2_fixed;
        last_one  <= !(mip && tex_levels)  ? 4'd0 : (tex_nu > tex_nv)   ? tex_nu  : tex_nv;
        last_two  <= !(mip && tex2_levels) ? 4'd0 : (tex2_nu > tex2_nv) ? tex2_nu : tex2_nv;
    end

    rast_persp u_persp (
        .clk  (clk),
        .s    (second ? s2_v : s_v),
        .t    (second ? t2_v : t_v),
        .q    (persp ? q_v : Q_ONE),
        .base (second ? base_two  : base_one),
        .fixed(second ? fixed_two : fixed_one),
        .last (second ? last_two  : last_one),
        .up   (up),
        .u    (u_div),
        .v    (v_div),
        .level(level_div),
        .frac (frac_div),
        .zeros(zeros_div),
        .recip(recip_div)
    );

    // ---- the pixel's own colour -----------------------------------------------------
    // The vertices' alpha (255 without), red, green, blue (the constant colour
    // without shading), each through the same way whether it is linear or in
    // perspective. What is not from the vertices is a linear number that stays the same.
    logic [31:0] c_21;                          // there in stage 21, with what comes out of the delay line below

    wire [23:0]  constant = wide(color);

    rast_persp_color u_persp_color (
        .clk,
        .on   ({persp_color && vtx_alpha, {3{persp_color}}}),
        .c    ({vtx_alpha ? a_v : {8'd0, 8'hFF, 16'd0},
                shade ? r_v : {8'd0, constant[23:16], 16'd0},
                shade ? g_v : {8'd0, constant[15:8],  16'd0},
                shade ? b_v : {8'd0, constant[7:0],   16'd0}}),
        .n    (zeros_div),
        .r    (recip_div),
        .color(c_21)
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

    // A 16-bit colour with 8 bits per part: the upper bits repeated below.
    function automatic logic [23:0] wide(input logic [15:0] c);
        return {c[15:11], c[15:13], c[10:5], c[10:9], c[4:0], c[4:2]};
    endfunction

    // A texel with 8 bits per part, alpha on top: what its 16 bits are is
    // the texture's format. Each part's upper bits are repeated below.
    function automatic logic [31:0] texel(input logic [15:0] c, input logic [1:0] fmt);
        if (fmt[1])      return {c[15:12], c[15:12], c[11:8], c[11:8], c[7:4], c[7:4], c[3:0], c[3:0]};
        else if (fmt[0]) return {{8{c[15]}}, c[14:10], c[14:12], c[9:5], c[9:7], c[4:0], c[4:2]};
        else             return {8'hFF, wide(c)};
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

    // The same for the two levels of trilinear filtering, in two halves, as
    // the two colours come one after the other: (16 - f)/16 of the first, in
    // sixteenths (0..4080), and then that with f/16 of the second, as an
    // 8-bit part rounded down. Together they are `across`, which is 16 *
    // from + (to - from) * f.
    function automatic logic [11:0] rest(input logic [7:0] from, input logic [3:0] f);
        logic signed [17:0] share;
        share = times($signed({6'd0, from}), f);
        return {from, 4'd0} - share[11:0];
    endfunction

    function automatic logic [7:0] with_rest(input logic [11:0] kept, input logic [7:0] to, input logic [3:0] f);
        logic signed [17:0] share;
        logic [11:0]        sixteenths;
        share    = times($signed({6'd0, to}), f);
        sixteenths = kept + share[11:0];
        return sixteenths[11:4];
    endfunction

    // Between two such results, f/16 of the way, rounded to an 8-bit part.
    function automatic logic [7:0] down(input logic [11:0] from, input logic [11:0] to, input logic [3:0] f);
        logic signed [17:0] sum;
        sum = 18'({from, 4'd0}) + times($signed({2'd0, to}) - $signed({2'd0, from}), f) + 18'sd128;
        return sum[15:8];
    endfunction

    // A texture's part times a colour's, where the colour's 255 stands for
    // 1: part * (colour + 1) / 256. The multiplication is done a clock before,
    // without the + 1, which is the part added once more.
    function automatic logic [7:0] whole(input logic [15:0] times_by, input logic [7:0] part);
        logic [15:0] sum;
        sum = times_by + 16'(part);
        return sum[15:8];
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

    // A pixel's number on a surface in Morton order (mode bit 8): the
    // bits of x and y in turn for `turns` bits of each, and above them what
    // is left of the two (which only the surface's longer side has, so
    // either will do: both are taken). It takes the place of row * width +
    // x in all that follows: the memory address, and the place in the depth
    // buffer. sim/models/raster_model.py has it as `place_in`.
    function automatic logic [19:0] in_turn(input logic [9:0] x, input logic [9:0] row_, input logic [3:0] turns);
        logic [19:0] number;
        logic [9:0]  either;
        either = x | row_;
        for (int i = 0; i < 20; i++) begin
            if (5'(i) < {turns, 1'b0})   number[i] = i[0] ? row_[i/2] : x[i/2];
            else if (i - int'(turns) < 10) number[i] = either[4'(i - int'(turns))];
            else                         number[i] = 1'b0;
        end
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
    localparam int unsigned CMB = TEX + 3;    // 36: has the two textures' as one
    localparam int unsigned FOG = CMB + 4;    // 40: has that combined with the pixel's own colour, and goes into the fog
    localparam int unsigned END = FOG + 1;    // 41: the last

    // Up to the queue. What a pixel comes with and needs again after
    // the division waits in a delay line (rtl/common/delay_line.sv): given to
    // it in the clock before stage 0 and out of it in stage 21, as if it had
    // gone through the stages' registers. Only "there is a pixel" does that.
    logic           pv [0:QIN];        // there is a pixel in the stage
    logic [15:0]    z_21;              // its depth
    logic [20:0]    a_21;              // its number on the surface
    logic [2:0]     t_21;              // half the dithering pattern's number here, or 0
    logic           h_21;              // with trilinear filtering: it is here for its own level, and once more after that
    logic           px2 [0:QIN];       // it is here for the second texture

    delay_line #(.WIDTH(16 + 21 + 3 + 1), .DELAY(QIN + 1)) u_wait (
        .clk,
        .in ({z_v, at_v, dots_v, to_up}),
        .out({z_21, a_21, t_21, h_21})
    );

    /* verilator lint_off UNUSEDSIGNAL */
    logic signed [19:0] uq_20, vq_20;  // u and v: 16 whole bits with the sign, 4 of the fraction
    /* verilator lint_on UNUSEDSIGNAL */
    logic [3:0]     ku_20, kv_20;      // the level is 2**ku_20 texels wide and 2**kv_20 high,
    logic [TB-1:0]  across_20;         //   and those less 1
    logic [TB-1:0]  down_20;
    logic [3:0]     ku_21, kv_21;
    logic [3:0]     turns_21;          // the smaller of the two: u and v take turns for that many bits
    logic [3:0]     fl_20, fl_21;      // sixteenths of the way to the next level
    logic [TB-1:0]  u0_21, v0_21;      // the upper left texel
    logic [3:0]     fu_21, fv_21;      // the fractions of u and v

    // A level is half as wide and half as high as the one before, but not
    // less than one texel.
    // (Both textures' sizes and settings come from the register block; of which
    // of the two they are taken is decided a stage early, into registers.)
    logic [3:0]     nu_19, nv_19;      // the texture's size,
    logic           filter_19, filter_20;   //   whether it is filtered
    logic [1:0]     clamp_19, clamp_20;     //   and clamped

    // Clamped: a whole number below 0 is taken as 0, and the level's last
    // texel or any beyond it as the last; the fraction is then 0. (So the
    // neighbour to the right or below, which is still read with bilinear
    // filtering, weighs nothing.)
    wire            u_edge_20 = clamp_20[0] && (uq_20[19] || uq_20[18:4] >= 15'(across_20));
    wire            v_edge_20 = clamp_20[1] && (vq_20[19] || vq_20[18:4] >= 15'(down_20));
    wire [3:0]      ku_div = (nu_19 > level_div) ? nu_19 - level_div : 4'd0;
    wire [3:0]      kv_div = (nv_19 > level_div) ? nv_19 - level_div : 4'd0;

    // The queue, and what comes out of it.
    localparam int unsigned QW = 16 + 21 + 32 + 3 + 1 + 1 + 4 + 12 + 2 * TB + 8;

    logic           v_24;
    logic [15:0]    z_24;
    logic [20:0]    a_24;
    logic [31:0]    c_24;
    logic [2:0]     t_24;
    logic           h_24;
    logic           x_24;              // it is here for the second texture
    logic [3:0]     fl_24;
    logic [3:0]     ku_24, kv_24, turns_24;
    logic [TB-1:0]  u0_24, v0_24;
    logic [3:0]     fu_24, fv_24;

    // After the queue.
    logic           sv [QO+1:END];     // there is a pixel in the stage
    logic [15:0]    sz [QO+1:END];     // its depth
    logic [20:0]    sa [QO+1:FOG];     // its number on the surface
    logic [31:0]    sc [QO+1:CMB];     // its own colour (the alpha on top is used up to stage 34)
    logic           sh [QO+1:MIX];     // with trilinear filtering: it is here for its own level, and comes once more
    logic           sx [QO+1:TEX];     // it is here for the second texture
    logic [3:0]     fl [QO+1:MIX];     // sixteenths of the way to the next level
    logic [2:0]     st [QO+1:END];     // the dithering pattern's
    logic [3:0]     fu [QO+1:HIT+1];   // the fraction of u,
    logic [3:0]     fv [QO+1:HIT+2];   //   and of v
    logic [AW-1:0]  sm_41;             // its memory address,
    logic [DAW-1:0] pd_41;             //   its place in the depth buffer,
    logic           pk_41;             //   if it has one

    // Stage 25. A texel's place in its level is what u gives to it and
    // what v gives to it, one on top of the other (`share` below): so the
    // four texels' places are four pairs of these.
    logic [2*TB-1:0] su0_25, su1_25;   // u's share for the upper left texel, and for its neighbour to the right
    logic [2*TB-1:0] sv0_25, sv1_25;   // v's share for it, and for its neighbour below
    logic [2*TB+1:0] start_25;         // where the level begins, counted from the texture's address,
    logic [AW-BLOCK-1:0] base_25;      //   which is this, in blocks
    logic            filter_25;        // the texture is filtered
    logic [1:0]      format_29;        // the texel format of the texels that are there next
    logic [7:0]      from [QO+2:HIT];  // which quarter each texel is in: lower right, lower left, upper right, upper left
    logic [31:0]    t00_30, t01_30, t10_30, t11_30;   // the four texels, 8 bits a part, alpha on top
    // (Four parts: blue, green, red and, as part 3, alpha.)
    logic [11:0]    upper_31 [4];      // the upper two texels mixed, for each part; in sixteenths
    logic [11:0]    lower_31 [4];
    logic [7:0]     tex_32 [4];        // the texture's colour and alpha, from one level
    logic [11:0]    own_33 [4];        // with trilinear filtering: those from the pixel's own level
                                       //   (their share of the mix, in sixteenths),
    logic           mixed_32;          //   kept while that visit ends; the one in stage 32 is mixed with them
    logic [7:0]     tex_33 [4];        // the texture's colour and alpha
    logic           duo_33;            // a copy near here of `duo`
    logic [7:0]     first_34 [4];      // with two textures: the first one's, kept while its visit ends
    logic           two_scaled, two_mixed, two_plain;  // which kind of combine mode it is (none of them: one texture),
    logic           two_less, two_twice, two_own;      //   and which of the kind: copies near here
    logic signed [8:0]  duo_term_34 [3];   // of the two: what is multiplied, by what,
    logic [8:0]         duo_weight_34 [3];
    logic signed [8:0]  duo_base_34 [3];   //   and what is added after that
    logic signed [18:0] duo_times_35 [3];
    logic signed [8:0]  duo_base_35 [3];
    logic [7:0]     alpha_34, alpha_35;    // the texture's alpha; of two, the first one's
    logic [7:0]     tex_36 [4];        // the texture's or the two textures' colour and alpha
    logic [1:0]     ended;             // visits that have just ended and were not their pixel's last: 0 to 2
    logic              scaled, summed, decal;  // which kind of colour combine mode it is (none of them: no texture),
    logic              less_128, twice;        //   and which of the kind: copies near here
    logic signed [8:0]  term_37 [3];   // what is multiplied: -255 .. 255,
    logic [8:0]         weight_37 [3]; //   by what: 0 .. 256,
    logic signed [8:0]  base_37 [3];   //   and what is added after that: -128 .. 255
    logic signed [18:0] times_38 [3];
    logic signed [8:0]  base_38 [3];
    logic [23:0]       c_39, c_40;     // the pixel's colour, combined with the texture's
    logic [7:0]        alpha_near;     // the constant alpha, as it was a clock ago
    logic              vtx_alpha_out;  // copies near here of `no_vtx_alpha`,
    logic              tex_alpha_out;  //   and of `no_tex_alpha`, or there is no texture
    logic [15:0]       own_35;         // the constant alpha times the vertices', but for what `whole` adds,
    logic [7:0]        own_36;         //   and with it: the pixel's own alpha
    logic [7:0]        own_37, own_38; //   (or without the vertices': the constant alpha)
    logic [7:0]        tex_a_37;       // the texture's alpha, or 255
    logic [15:0]       alpha_38;       // those two multiplied, but for what `whole` adds
    logic [7:0]        a_39;           // the pixel's alpha,
    logic [7:0]        al [FOG:END];   //   on its way to the FIFO,
    logic              ak [FOG:END];   //   and whether it passed the alpha test
    logic signed [8:0] step_40 [3];    // from it to the fog's colour, for each part
    logic [8:0]        fog_40;         // how much of that way it goes: 0..256
    logic [23:0]       c_41;           // in the fog

    wire [23:0]        fog_wide = wide(fog_color);

    rast_fog u_fog (
        .clk   (clk),
        .we    (fog_we),
        .at    (fog_at),
        .value (fog_value),
        .on    (fog),
        .depth (sz[FOG-4]),
        .weight(fog_40)
    );

    rast_queue #(.WIDTH(QW), .DEPTH(FIFO_DEPTH)) u_queue (
        .clk      (clk),
        .rst      (rst),
        .in_valid (pv[QIN]),
        .in_data  ({z_21, a_21, c_21, t_21, h_21, px2[QIN], fl_21, ku_21, kv_21, turns_21, u0_21, v0_21, fu_21, fv_21}),
        .hold     (cache_busy),
        .back     (lk_miss),
        .out_valid(v_24),
        .out_data ({z_24, a_24, c_24, t_24, h_24, x_24, fl_24, ku_24, kv_24, turns_24, u0_24, v0_24, fu_24, fv_24}),
        .done     (sv[HIT] && lk_hit)
    );

    // Where a texel is in the memory, counted from the texture's address
    // (sim/models/raster_model.py, texel_place): where its level begins,
    // and in the level the bits of u and v in turn for as many bits as the
    // level's shorter side has (`turns`), with what is left of the longer
    // side above them. Nothing is added up for that:
    //
    // A texel's place in its level is `share` of u with `share` of v
    // (`is_v`) on top: below 2 * turns each has every other bit, above it
    // both have the same places, and only the longer side has bits there
    // (u and v are cut to the level's sides before).
    function automatic logic [2*TB-1:0] share(input logic [TB-1:0] x, input logic [3:0] turns, input logic is_v);
        logic [2*TB-1:0] out;
        for (int i = 0; i < 2 * TB; i++) begin
            if (5'(i) < {turns, 1'b0})     out[i] = (i[0] == is_v) && x[i/2];
            else if (i - int'(turns) < TB) out[i] = x[i - int'(turns)];
            else                           out[i] = 1'b0;
        end
        return out;
    endfunction

    // And where a level begins is a 1 for each level before it, which are
    // powers of two, each smaller than the one before: of this pattern for
    // the texture, the bits above the level's own size. (For a square
    // texture the pattern is every other bit. A texture without mip levels
    // is drawn from level 0 only, which has nothing before it: whether
    // there are mip levels need not be asked here.)
    function automatic logic [2*TB+1:0] starts(input logic [3:0] nu, input logic [3:0] nv);
        logic [2*TB+1:0] out;
        logic [3:0]      apart;
        logic [4:0]      sum;
        apart = (nu > nv) ? nu - nv : nv - nu;
        sum   = 5'(nu) + 5'(nv);
        for (int i = 0; i <= 2 * TB + 1; i++)
            out[i] = (i < int'(apart)) || (i <= int'(sum) && i[0] == apart[0]);
        return out;
    endfunction

    // For each texture, in registers: these only depend on its size.
    logic [2*TB+1:0] starts_one, starts_two;
    always_ff @(posedge clk) begin
        starts_one <= starts(tex_nu, tex_nv);
        starts_two <= starts(tex2_nu, tex2_nv);
    end

    // The bits above bit `size`.
    function automatic logic [2*TB+1:0] above(input logic [4:0] size);
        logic [2*TB+1:0] out;
        for (int i = 0; i <= 2 * TB + 1; i++) out[i] = (i > int'(size));
        return out;
    endfunction

    wire [TB-1:0] across_24 = TB'((9'd1 << ku_24) - 9'd1);
    wire [TB-1:0] down_24   = TB'((9'd1 << kv_24) - 9'd1);
    wire [TB-1:0] u1_24     = (u0_24 + TB'(1)) & across_24;      // the neighbours to the right and below
    wire [TB-1:0] v1_24     = (v0_24 + TB'(1)) & down_24;

    // Stage 25's four texels. The cache is four memories, one for each
    // value of an address's lowest two bits ("quarter"; the texture's
    // address has none), and is asked for one word of each: the quarter
    // gives those two bits itself, and is told the rest of the address.
    // Where the level is two or more texels each way, the lowest two bits
    // are the lowest of v and of u, so the four texels are in four
    // quarters: quarter {b, a} gets the u of the two that has a for its
    // lowest bit, and the v that has b.
    //
    // Where the level is one texel high (or wide), the texels are two, each
    // twice, and the lowest two bits are both u's (or v's). The same rule
    // still gives every quarter the right rest of the address. Two
    // neighbours have the same rest, and then either will do, unless one
    // ends in 11 and the other in 00: those are in quarters 3 and 0, which
    // differ in both bits, so choosing by either bit tells them apart. (By
    // bit 0 for u's share and bit 1 for v's, which is where the lowest bit
    // of v is when there are two or more texels each way.) Which quarter
    // each of the four texels then comes from is what its place's lowest
    // two bits say: q00 and so on.
    logic [3:0]               need_25;
    logic [3:0][2*TB+1:0]     place_25;
    wire  [1:0]               q00_25 = su0_25[1:0] | sv0_25[1:0] | start_25[1:0];
    wire  [1:0]               q01_25 = su1_25[1:0] | sv0_25[1:0] | start_25[1:0];
    wire  [1:0]               q10_25 = su0_25[1:0] | sv1_25[1:0] | start_25[1:0];
    wire  [1:0]               q11_25 = su1_25[1:0] | sv1_25[1:0] | start_25[1:0];

    always_comb begin
        for (int qt = 0; qt < 4; qt++) begin
            place_25[qt] = start_25 | (2*TB+2)'(((su0_25[0] == qt[0]) ? su0_25 : su1_25)
                                              | ((sv0_25[1] == qt[1]) ? sv0_25 : sv1_25));
        end
        // Without filtering only the upper left texel counts. (With it, all
        // four quarters are asked, also where the texels are only two: the
        // other quarters' words are then in the same blocks as those two.)
        if (!texture)     need_25 = 4'b0000;
        else if (!filter_25) need_25 = 4'b0001 << q00_25;
        else              need_25 = 4'b1111;
    end

    wire [31:0]     t00 = t00_30;
    wire [31:0]     t01 = t01_30;
    wire [31:0]     t10 = t10_30;
    wire [31:0]     t11 = t11_30;

    // The alpha compare function, as the depth's, a stage after the alpha is there.
    wire a_less  = a_39 < alpha_ref;
    wire a_equal = a_39 == alpha_ref;
    wire a_pass  = (alpha_func[0] && a_less) || (alpha_func[1] && a_equal) || (alpha_func[2] && !a_less && !a_equal);

    // Stage 26's block numbers, from which the top bit of a block's place in
    // the cache is taken too.
    logic [3:0][AW-BLOCK-1:0] block_25;
    always_comb for (int qt = 0; qt < 4; qt++) block_25[qt] = base_25 + (AW - BLOCK)'(place_25[qt][2*TB+1:BLOCK]);

    // Stages 36 and 39, a colour's part: base + term * weight / 256, or / 128, stopped
    // at 0 and 255. The sum is -128 .. 510, so its upper two bits say all:
    // below 0, or else above 255.
    /* verilator lint_off UNUSEDSIGNAL */
    function automatic logic [7:0] stopped(input logic signed [18:0] scaled_term, input logic signed [8:0] base, input logic by_two);
        logic signed [9:0] sum;
        sum = 10'(base) + (by_two ? 10'(scaled_term >>> 7) : 10'(scaled_term >>> 8));
        return sum[9] ? 8'h00 : sum[8] ? 8'hFF : sum[7:0];
    endfunction
    /* verilator lint_on UNUSEDSIGNAL */

    // Stage 34: the alpha that two textures are mixed by, the vertices' or the
    // second texture's.
    wire [7:0] mix_33 = two_own ? tex_33[3] : sc[TEX][31:24];

    // Stage 42.
    logic          fifo_in_valid;
    logic [AW-1:0] fifo_in_addr;
    logic [23:0]   fifo_in_color;
    logic [7:0]    fifo_in_alpha;
    logic [2:0]    fifo_in_dither;
    logic          rejected;      // a pixel has just failed the alpha test, or passed with `depth_only`

    always_ff @(posedge clk) begin
        // What every stage up to the queue passes on.
        pv[0] <= visit && !rst;
        px2[0] <= second;
        for (int i = 1; i <= QIN; i++) begin
            pv[i]  <= pv[i-1] && !rst;
            px2[i] <= px2[i-1];
        end

        // 19: the size and settings of the texture that this visit is for
        nu_19     <= px2[DIV-2] ? tex2_nu : tex_nu;
        nv_19     <= px2[DIV-2] ? tex2_nv : tex_nv;
        filter_19 <= px2[DIV-2] ? tex2_filter : filter;
        clamp_19  <= px2[DIV-2] ? tex2_clamp : tex_clamp;
        filter_20 <= filter_19;
        clamp_20  <= clamp_19;

        // 20: bilinear filtering takes the texels whose *centres* are around
        // the pixel, and a texel's centre is half a texel in from its corner.
        // Half a texel is 8 in the fraction's 4 bits.
        uq_20   <= filter_19 ? u_div - 20'sd8 : u_div;
        vq_20   <= filter_19 ? v_div - 20'sd8 : v_div;
        ku_20     <= ku_div;
        kv_20     <= kv_div;
        fl_20     <= frac_div;
        across_20 <= TB'((9'd1 << ku_div) - 9'd1);
        down_20   <= TB'((9'd1 << kv_div) - 9'd1);

        // 21
        ku_21    <= ku_20;
        kv_21    <= kv_20;
        turns_21 <= (ku_20 < kv_20) ? ku_20 : kv_20;
        fl_21    <= fl_20;
        u0_21    <= !u_edge_20 ? TB'(uq_20[11:4]) & across_20 : uq_20[19] ? '0 : across_20;
        v0_21    <= !v_edge_20 ? TB'(vq_20[11:4]) & down_20   : vq_20[19] ? '0 : down_20;
        fu_21 <= (filter_20 && !u_edge_20) ? uq_20[3:0] : 4'd0;
        fv_21 <= (filter_20 && !v_edge_20) ? vq_20[3:0] : 4'd0;

        // After the queue. A miss empties stages 25 to 29: the queue gives
        // those pixels again.
        sv[QO+1] <= v_24 && !lk_miss && !rst;
        sz[QO+1] <= z_24;
        sa[QO+1] <= a_24;
        sc[QO+1] <= c_24;
        st[QO+1] <= t_24;
        sh[QO+1] <= h_24;
        sx[QO+1] <= x_24;
        fl[QO+1] <= fl_24;
        fu[QO+1] <= fu_24;
        fv[QO+1] <= fv_24;
        for (int i = QO + 2; i <= END; i++) begin
            if (i <= HIT)          sv[i] <= sv[i-1] && !lk_miss && !rst;
            else if (i == HIT + 1) sv[i] <= sv[i-1] && lk_hit && !rst;
            else if (i == TEX)     sv[i] <= sv[i-1] && !sh[MIX] && !rst;             // the own level's visit ends here,
            else if (i == TEX + 1) sv[i] <= sv[i-1] && (!duo_33 || sx[TEX]) && !rst; //   and the first texture's here
            else                   sv[i] <= sv[i-1] && !rst;
            sz[i] <= sz[i-1];
        end
        for (int i = QO + 2; i <= FOG; i++) sa[i] <= sa[i-1];
        for (int i = QO + 2; i <= CMB; i++) sc[i] <= sc[i-1];
        for (int i = QO + 2; i <= MIX; i++) begin
            sh[i] <= sh[i-1];
            fl[i] <= fl[i-1];
        end
        for (int i = QO + 2; i <= TEX; i++) sx[i] <= sx[i-1];
        for (int i = QO + 2; i <= END; i++) st[i] <= st[i-1];
        for (int i = QO + 2; i <= HIT + 1; i++) fu[i] <= fu[i-1];
        for (int i = QO + 2; i <= HIT + 2; i++) fv[i] <= fv[i-1];
        sm_41 <= dst_base + AW'(sa[FOG]);
        pd_41 <= sa[FOG][DAW-1:0];
        pk_41 <= (sa[FOG] < 21'(DEPTH_WORDS));

        // 25
        su0_25   <= share(u0_24, turns_24, 1'b0);
        su1_25   <= share(u1_24, turns_24, 1'b0);
        sv0_25   <= share(v0_24, turns_24, 1'b1);
        sv1_25   <= share(v1_24, turns_24, 1'b1);
        start_25 <= (x_24 ? starts_two : starts_one) & above(5'(ku_24) + 5'(kv_24));
        base_25   <= x_24 ? tex2_base[AW-1:BLOCK] : tex_base[AW-1:BLOCK];
        filter_25 <= x_24 ? tex2_filter : filter;

        // 26: the cache is asked. (The texture's address has no bits below
        // a block's size, so a texel's place in its block is that of its
        // place in the texture.) While pixels have two textures each has half
        // of the cache, and the top bit of a block's place is which of them.
        lk_valid <= sv[QO+1] && !lk_miss && !rst;
        lk_need  <= need_25;
        for (int qt = 0; qt < 4; qt++) begin
            lk_block[qt] <= block_25[qt];
            lk_top[qt]   <= duo ? sx[QO+1] : block_25[qt][SETS-1];
            lk_word[qt]  <= place_25[qt][BLOCK-1:2];
        end
        from[QO+2] <= {q11_25, q10_25, q01_25, q00_25};
        for (int i = QO + 3; i <= HIT; i++) from[i] <= from[i-1];

        // 30: each texel from the quarter that its lowest bits say, and
        // widened as the texture's format says. (Here and not in stage 31,
        // where the format's choice came before the filter's subtraction,
        // multiplication and addition: that was the design's slowest path,
        // and four of eight placements failed on it.)
        format_29 <= sx[HIT-1] ? tex2_format : tex_format;
        t00_30 <= texel(lk_data[from[HIT][1:0]], format_29);
        t01_30 <= texel(lk_data[from[HIT][3:2]], format_29);
        t10_30 <= texel(lk_data[from[HIT][5:4]], format_29);
        t11_30 <= texel(lk_data[from[HIT][7:6]], format_29);

        // 31, 32
        for (int part = 0; part < 4; part++) begin
            upper_31[part] <= across(t00[8*part +: 8], t01[8*part +: 8], fu[HIT+1]);
            lower_31[part] <= across(t10[8*part +: 8], t11[8*part +: 8], fu[HIT+1]);
            tex_32[part]   <= down(upper_31[part], lower_31[part], fv[HIT+2]);
        end

        // 33: with trilinear filtering, the pixel that is here for the
        // first time leaves its colour, and the one that is here again is
        // mixed with it: so many sixteenths of the way from that one to its
        // own. What is left is the first colour's share of the mix, already
        // multiplied: the second time only its own share is added. (As
        // subtraction, multiplication and addition in the second clock,
        // this was the design's slowest path. Both times the pixel has
        // the same number of sixteenths: checked at the end of this file.)
        for (int part = 0; part < 4; part++) begin
            if (sv[MIX] && sh[MIX]) own_33[part] <= rest(tex_32[part], fl[MIX]);
            tex_33[part] <= mixed_32 ? with_rest(own_33[part], tex_32[part], fl[MIX]) : tex_32[part];
        end
        mixed_32 <= sx[MIX-1] ? second2 : levels2;

        // 34 .. 36: two textures. The first one's visit leaves its colour and
        // alpha; the second one's, which comes next, is combined with them:
        // what goes in, the products, the sums, as for the pixel's own colour
        // below. The alpha is the first one's. (The second one's visit is kept too,
        // when the first one's has been used: that does no harm.)
        duo_33     <= duo;
        two_scaled <= duo && !tex2_combine[2] && !tex2_combine[1];
        two_plain  <= duo && !tex2_combine[2] && tex2_combine[1];
        two_mixed  <= duo && tex2_combine[2];
        two_less   <= duo && tex2_combine == 3'd3;
        two_twice  <= duo && tex2_combine == 3'd1;
        two_own    <= tex2_combine[0];
        for (int part = 0; part < 4; part++)
            if (sv[TEX]) first_34[part] <= tex_33[part];
        for (int part = 0; part < 3; part++) begin
            duo_term_34[part]   <= $signed({1'b0, two_scaled ? first_34[part] : tex_33[part]})
                                 - $signed({1'b0, two_mixed ? first_34[part] : 8'd0});
            duo_weight_34[part] <= two_scaled ? {1'b0, tex_33[part]} + 9'd1
                                 : two_mixed  ? {1'b0, mix_33} + {8'd0, mix_33[7]}
                                 :              {two_plain, 8'd0};
            duo_base_34[part]   <= two_scaled ? 9'sd0
                                 : two_less   ? {{2{!first_34[part][7]}}, first_34[part][6:0]}
                                 : duo_33     ? {1'b0, first_34[part]}
                                 :              {1'b0, tex_33[part]};
            duo_times_35[part]  <= duo_term_34[part] * $signed({1'b0, duo_weight_34[part]});
            duo_base_35[part]   <= duo_base_34[part];
            tex_36[part]        <= stopped(duo_times_35[part], duo_base_35[part], two_twice);
        end
        alpha_34  <= duo_33 ? first_34[3] : tex_33[3];
        alpha_35  <= alpha_34;
        tex_36[3] <= alpha_35;

        // A visit ends before stage 33 or before stage 34. Both in one clock
        // too: the first texture's last visit, and behind it the second's
        // for its own level.
        ended <= rst ? 2'd0 : 2'(sv[MIX] && sh[MIX]) + 2'(sv[TEX] && duo_33 && !sx[TEX]);

        // 35, 36: the pixel's own alpha, a product with a register on either
        // side. (Without vertex alpha that is 255 there, and this the
        // constant alpha.)
        alpha_near <= alpha;
        own_35     <= alpha_near * sc[TEX+1][31:24];
        own_36     <= whole(own_35, alpha_near);

        // 37 .. 39: the colours combined, and the alphas multiplied: what
        // goes in, the products, the sums. (See the top. A choice in the same
        // clock as the product, before it or behind it, was the design's
        // slowest path twice.) What the choice goes by comes from the
        // register block, which is not near: copies are made here in every
        // clock. None of it changes while a pixel is on its way.
        scaled        <= texture && color_combine[2:1] == 2'b00;
        summed        <= texture && color_combine[2:1] == 2'b01;
        decal         <= texture && color_combine[2];
        less_128      <= texture && color_combine[2:0] == 3'd3;
        twice         <= texture && color_combine[2:0] == 3'd1;
        vtx_alpha_out <= no_vtx_alpha;
        tex_alpha_out <= no_tex_alpha || !texture;
        for (int part = 0; part < 3; part++) begin
            term_37[part]   <= $signed({1'b0, tex_36[part]}) - $signed({1'b0, decal ? sc[CMB][8*part +: 8] : 8'd0});
            weight_37[part] <= scaled ? {1'b0, sc[CMB][8*part +: 8]} + 9'd1
                             : decal  ? {1'b0, tex_36[3]} + {8'd0, tex_36[3][7]}
                             :          {summed, 8'd0};
            // (Less 128: bit 7 turned over, and below 0 if it was 0.)
            base_37[part]   <= scaled   ? 9'sd0
                             : less_128 ? {{2{!sc[CMB][8*part+7]}}, sc[CMB][8*part +: 7]}
                             :            {1'b0, sc[CMB][8*part +: 8]};
            times_38[part]  <= term_37[part] * $signed({1'b0, weight_37[part]});
            base_38[part]   <= base_37[part];
            c_39[8*part +: 8] <= stopped(times_38[part], base_38[part], twice);
        end
        own_37   <= vtx_alpha_out ? alpha_near : own_36;
        tex_a_37 <= tex_alpha_out ? 8'hFF : tex_36[3];
        alpha_38 <= own_37 * tex_a_37;
        own_38   <= own_37;
        a_39     <= whole(alpha_38, own_38);

        // 40, 41: the alpha test's result and the alpha, alongside.
        al[FOG] <= a_39;
        ak[FOG] <= a_pass;
        for (int i = FOG + 1; i <= END; i++) begin
            al[i] <= al[i-1];
            ak[i] <= ak[i-1];
        end

        // 40, 41: the fog
        c_40 <= c_39;
        for (int part = 0; part < 3; part++) begin
            step_40[part]      <= $signed({1'b0, fog_wide[8*part +: 8]}) - $signed({1'b0, c_39[8*part +: 8]});
            c_41[8*part +: 8]  <= towards(c_40[8*part +: 8], step_40[part], fog_40);
        end

        // 42
        depth_wr      <= sv[END] && ak[END] && depth_write && pk_41 && !rst;
        depth_waddr   <= pd_41;
        depth_wdata   <= sz[END];
        fifo_in_valid <= sv[END] && ak[END] && !depth_only && !rst;
        fifo_in_addr  <= sm_41;
        fifo_in_color  <= c_41;
        fifo_in_alpha  <= al[END];
        fifo_in_dither <= st[END];
        rejected      <= sv[END] && (!ak[END] || depth_only) && !rst;
    end

    // ---- to the memory --------------------------------------------------------------
    /* verilator lint_off UNUSEDSIGNAL */
    logic fifo_in_ready;            // always high (see on_the_way): looked at by the check below only
    /* verilator lint_on UNUSEDSIGNAL */

    // (In LUTs: from a block RAM's output to the blender's FIFO, which can be
    // far, was the design's slowest path in one placement of eight.)
    fifo_sync #(.WIDTH(AW + 24 + 8 + 3), .DEPTH(FIFO_DEPTH), .STYLE("distributed")) u_fifo (
        .clk      (clk),
        .rst      (rst),
        .in_data  ({fifo_in_addr, fifo_in_color, fifo_in_alpha, fifo_in_dither}),
        .in_valid (fifo_in_valid),
        .in_ready (fifo_in_ready),
        .out_data ({req_addr, req_color, req_alpha, req_dither}),
        .out_valid(req_valid),
        .out_ready(req_ready)
    );

    wire taken = req_valid && req_ready;

    always_ff @(posedge clk) begin
        if (rst) on_the_way <= '0;
        else     on_the_way <= on_the_way + CW'(visit) - CW'(rejected) - CW'(ended) - CW'(taken);
    end

    assign working = (state != S_IDLE) || (in_front != '0) || (on_the_way != '0) || depth_wr;

    // For the counters (rtl/rast/rast_regs.sv): both are flip-flops.
    assign pixel_in  = dv[1];
    assign pixel_out = fifo_in_valid;

    // ---- the engine's own claims, checked in simulation ---------------------------
    // Not rules for a user (those are `promise`s: see rtl/rast/rast_queue.sv,
    // which is told here that it never holds too much) but things that
    // the engine says of itself at the top of this file, and that nothing in
    // the hardware looks at. A simulation stops in the clock one is broken.
    // Not in the hardware: the synthesis front end defines SYNTHESIS.
`ifndef SYNTHESIS
    // Which places of the depth buffer have a write on its way: from the
    // clock in which a pixel asks for its depth (F1; `depth_raddr` goes out in every
    // clock, with a pixel or not) until it is found hidden, or fails the
    // alpha test, or two clocks after its write, in which the depth buffer
    // does not yet promise the new word (rtl/rast/rast_depth.sv).
    logic           f_here [2**DAW];
    logic [DAW-1:0] f_asked_at [2:5];
    logic           f_known_5;
    logic           f_wrote [2];
    logic [DAW-1:0] f_wrote_at [2];

    wire f_asks = dv[1] && (da_1 < 21'(DEPTH_WORDS));

    always_ff @(posedge clk) begin
        f_wrote    <= '{depth_wr, f_wrote[0]};
        f_wrote_at <= '{depth_waddr, f_wrote_at[0]};
        f_asked_at[2] <= da_1[DAW-1:0];
        for (int i = 3; i <= 5; i++) f_asked_at[i] <= f_asked_at[i-1];
        f_known_5 <= dk[4];

        if (hidden && f_known_5)                    f_here[f_asked_at[5]] <= 1'b0;
        if (sv[END] && !ak[END] && pk_41)           f_here[pd_41] <= 1'b0;
        if (f_wrote[1])                             f_here[f_wrote_at[1]] <= 1'b0;
        if (f_asks && depth_write)                  f_here[da_1[DAW-1:0]] <= 1'b1;
        if (rst) for (int i = 0; i < 2**DAW; i++)   f_here[i] <= 1'b0;
    end

    // With trilinear filtering: the sixteenths the pixel had the first time.
    logic [3:0] f_first;
    always_ff @(posedge clk) if (sv[MIX] && sh[MIX]) f_first <= fl[MIX];

    // For how many clocks nothing has been anywhere between stage 0 and the
    // memory, although `on_the_way` counts something. (The queue gives out what it
    // has within a few clocks if the cache does not hold it.)
    logic [4:0] f_nowhere;
    logic       f_some;
    // And the same between the walk and the visits, for `in_front`.
    logic [4:0] f_nowhere_front;
    logic       f_some_front;
    always_comb begin
        f_some_front = passed || hidden || valid_v;
        for (int i = 1; i <= 4; i++)        f_some_front |= dv[i];
        f_some = v_24 || cache_busy || lk_miss || fifo_in_valid || req_valid || rejected || ended != 2'd0;
        for (int i = 0; i <= QIN; i++)      f_some |= pv[i];
        for (int i = QO + 1; i <= END; i++) f_some |= sv[i];
    end
    always_ff @(posedge clk) begin
        if (rst || f_some || on_the_way == '0) f_nowhere <= '0;
        else if (f_nowhere != 5'd31)           f_nowhere <= f_nowhere + 5'd1;
        if (rst || f_some_front || in_front == '0) f_nowhere_front <= '0;
        else if (f_nowhere_front != 5'd31)     f_nowhere_front <= f_nowhere_front + 5'd1;
    end

    always_ff @(posedge clk) begin
        if (!rst) begin
            // "Both times the pixel is as far between its two levels": the
            // mix takes 16 - f from the first visit and f from the second.
            assert (!((sx[MIX] ? second2 : levels2) && sv[MIX] && !sh[MIX] && fl[MIX] != f_first))
                else $error("with trilinear filtering, a pixel's second visit has another fraction than its first");

            // "The engine counts the pixels": what `on_the_way` says is on
            // its way is somewhere. If it counts too many, the walk stops
            // for ever once 64 are too many.
            assert (f_nowhere != 5'd31)
                else $error("on_the_way counts pixels that are nowhere");
            assert (f_nowhere_front != 5'd31)
                else $error("in_front counts pixels that are nowhere");
            assert (!(passed && !ahead_ready))
                else $error("the FIFO `ahead` is full and a pixel is lost: in_front has miscounted");

            // "The FIFO must always have room for what is on its way": it
            // has no way to say no (fifo_sync drops what it is given when
            // full, without a word).
            assert (!(fifo_in_valid && !fifo_in_ready))
                else $error("the pixel FIFO is full and a pixel is lost: on_the_way has miscounted");

            // "Two pixels of the same address are never in the engine
            // together": never a depth read while a write to its place is on
            // its way, or the pixel is compared with the depth as it was.
            assert (!(f_asks && depth_test && f_here[da_1[DAW-1:0]]))
                else $error("a depth is read while a write to the same place is on its way: two pixels of one address");
        end
    end
`endif
endmodule
