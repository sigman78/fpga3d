// Registers of the rasteriser, a target on the register bus.
//
//   +0x00 RAST_CTRL      write  [0] set the whole depth buffer to "far";
//                               [1] forget the texture words that are kept
//                               (rtl/rast/rast_cache.sv): after writing to
//                               where a texture is;
//                               [2] set the counters at +0x24 to +0x38 to 0;
//                               any write also starts the parameter list afresh
//                        read   [0] busy
//   +0x04 RAST_DST_BASE  [23:0] memory word address of the destination surface
//   +0x08 RAST_DST_SIZE  [26:16] its height, [10:0] its width, in pixels; at most 1024
//   +0x0C RAST_MODE      [0] depth test: draw a pixel only if it is nearer than
//                            the depth buffer's value there
//                        [1] depth write: a drawn pixel's depth goes into the buffer
//                        [2] shading: red, green and blue change across the
//                            triangle (else every pixel has RAST_COLOR)
//                        [3] dithering
//                        [4] texture: the colour is multiplied by the texture's
//                        [5] filtering: a mix of the four texels around, not the nearest
//                        [6] perspective: with texture, the place in the texture
//                            is divided out per pixel (rtl/rast/rast_persp.sv)
//                        [7] MIP levels: with texture, each pixel is drawn from
//                            the smaller copy of the texture that fits its
//                            size on the screen (if the texture has them)
//                        [8] the surface is in a texture's order ("Morton
//                            order"): pixel (x, y) is at RAST_DST_BASE + the
//                            bits of x and y in turn, and not at + y * width
//                            + x. They take turns for as many bits as the
//                            shorter side's logarithm (rounded up) says,
//                            and the rest of the longer side follows above.
//                            For drawing a texture: a surface whose sides
//                            are powers of two. (Any other has its pixels at
//                            addresses of their own all the same, with
//                            holes between them)
//                        [9] fog: the colour is moved towards RAST_FOG_COLOR,
//                            as far as the fog table says for the pixel's
//                            depth (rtl/rast/rast_fog.sv)
//                        [10] with MIP levels: each pixel is a mix of two
//                            levels, its own and the next ("trilinear");
//                            such pixels take two clocks each
//                        [11] the parameter list begins with the triangle's
//                            three corners, and the rows and edges (words 0
//                            to 18) are worked out here: see below
//                        [12] with bit 11: the list has each stepped value
//                            (depth, colour, the place in the texture) as it
//                            is at the three corners, and what the drawing
//                            steps with is worked out here: see below
//   +0x10 RAST_PARAM     write  [15:0] the next parameter word of a triangle;
//                               the last one starts the drawing
//                        read   [5:0] how many words of the list are there
//   +0x14 RAST_COLOR     [15:0] the colour of triangles drawn without shading
//   +0x18 RAST_TEX_BASE  [23:6] memory word address of the texture that
//                               triangles are drawn with: a multiple of 64
//                               (bits 5:0 are not kept)
//   +0x1C RAST_TEX_SIZE  [3:0] its width is 2**this, [7:4] its height
//                              2**this (each: above the largest there is, is
//                              taken as the largest)
//                        [8] and has its smaller copies ("MIP levels"), which
//                            follow it in the memory: each half as wide and
//                            half as high as the one before, but not less
//                            than 1, down to one word
//   +0x20 RAST_TEX_FETCHES read  how many blocks of 64 texture words have been
//                               fetched from the memory since the last
//                               "forget" (or reset)
//
// Counters, for finding out where the time goes. Read only; 32 bits, and
// they wrap around; all six are set to 0 by reset and by CTRL bit 2:
//   +0x24 RAST_TRIANGLES   triangles started
//   +0x28 RAST_PIXELS      pixels that the walk has sent off: those of a
//                          triangle that are on the surface
//   +0x2C RAST_WRITTEN     of those, the ones written to the memory (the
//                          others failed the depth test)
//   +0x30 RAST_FETCHED     blocks of texture fetched from the memory
//   +0x34 RAST_CLOCKS      clocks in which the rasteriser was busy: drawing,
//                          clearing the depth buffer, fetching or forgetting
//   +0x38 RAST_CACHE_CLOCKS  of those, the clocks in which the texture cache
//                          was fetching or forgetting, and no pixel moved
//                          past it
//
//   +0x3C RAST_FOG_COLOR [15:0] the colour of the fog
//   +0x40 RAST_FOG_TABLE write  [13:8] an entry of the fog table, [7:0] the
//                               amount of fog at depth entry * 1024: 0 none,
//                               255 nothing but fog. Reads as 0; a reset does
//                               not clear the table
//
//
// Corners kept here, and triangles by their numbers (docs/corners-kept.md):
//   +0x44 RAST_CORNER_AT write  [7:0] the number of the kept corner whose
//                               first word is written next
//                        read   [7:0] that number, [11:8] the word within it
//   +0x48 RAST_CORNER    write  [15:0] the next word of that corner; after
//                               its last the next corner's first
//   +0x4C RAST_KIND      [1:0] how the numbers written to RAST_DRAW make
//                              triangles: 0 (and 3) every three are one; 1
//                              each with the two before it (a strip); 2 each
//                              with the first and the one before it (a fan)
//                        [2]   triangles are left out by the way their
//                              corners go round on the screen, in the order
//                              their numbers came (a strip's every second
//                              triangle counts the other way round)
//                        [3]   which: 0 those that go clockwise, 1 the others
//                        A write begins anew: numbers before it are forgotten.
//   +0x50 RAST_DRAW      write  [7:0] the number of a kept corner; [15] begin
//                               anew with this one. The number that completes
//                               a triangle starts it; or, with texture and MIP
//                               levels on, the word written here after it
//                               does: the level's base for that triangle.
//                               (Any write here is followed by a busy clock or
//                               two, in which the word is looked at.)
//
// The parameter words, in order (sim/models/raster_model.py says what the
// rasteriser does with them, and has the same list as P_ names):
//    0       [0] direction: 0 the long edge is the left one, 1 the right one
//    1       first row
//    2, 3    rows along the first short edge; rows along the second
//    4..8    the long edge:         x in the first row, step, remainder, n, d
//    9..13   the first short edge:  the same
//   14..18   the second short edge: the same, in its own first row
//   19..24   depth: at the first pixel; added per row; added per pixel
//            (two words each, low half first: 16.16 fixed point)
//   25..42   with shading only: red, green, blue, six words each like depth
//   43..54   with texture only: u, v, six words each like depth, in texels;
//            with perspective they are S and T (u/w and v/w), 32 bits each
//   55..60   with texture and perspective only: Q (1/w), six words, 32 bits
//   61       with texture and MIP levels only: the level's base (signed, in
//            sixteenths of a level)
// Words that the mode leaves out are not sent: after word 24 comes word 43 if
// shading is off, and after word 54 comes word 61 if perspective is off. The
// list ends with the last word the mode has (24, 42, 54, 60 or 61), or any
// word after that one (if the mode was changed within a list).
// RAST_PARAM reads as the number of the word that comes next.
//
// With mode bit 11 the list begins with the three corners in place of words
// 0 to 18: x and y of the top corner, of the middle one and of the bottom
// one, in sixteenths of a pixel, signed (top to bottom by y; two with the
// same y in either order). They are kept in places 0 to 5, and after word 5
// comes word 19. When the list is complete, rtl/rast/rast_setup.sv makes
// words 0 to 18 from them, in about 150 clocks, and then the drawing starts.
// Nothing is drawn, and no triangle counted, if the corners are not in
// order, if no row's centre on the surface is between the top and the bottom
// one, or if the three are on one line.
//
// With mode bits 11 and 12 the stepped values follow the corners as they are
// at the three corners (top, middle, bottom), in the places where a value's
// six words begin:
//   19..21   depth, a word a corner
//   25..30   with shading: a corner's red in the upper half of a word and
//            green in the lower, then blue in the lower half of the next
//   43..54   with texture: u (or S) at the three corners, 32 bits each, low
//            half first, signed; then v (or T) the same
//   55..60   with perspective: Q the same, not signed
//   61       with MIP levels: the level's base, as ever
// After word 21 comes 25, or 43 without shading, or the end; after 30 comes
// 43 or the end. When the list is complete and rast_setup has made words 0
// to 18, rtl/rast/rast_values.sv makes each value's six words from its three
// (250 clocks a value), and then the drawing starts. Bit 12 without bit 11
// changes nothing.
//
// A kept corner is 16 words in a memory of 256 corners (four block RAMs):
//    0, 1    x and y, sixteenths of a pixel, signed
//    2       depth
//    3, 4    with shading: red and green in one word, blue in the next
//    5..8    with texture: u and v in texels, 32 bits each, low half first
//    9, 10   with texture and perspective: w, how near, 32 bits, not signed
// The words written to RAST_CORNER are those that the mode has at each
// word, in this order: after word 2 comes word 5 if shading is off, and a
// corner ends with the last word the mode has (2, 4, 8 or 10), or any word
// after that one. What a corner holds before it is written is not defined:
// reset does not clear the memory.
//
// A triangle by numbers is drawn as a list of values at the corners,
// whatever mode bits 11 and 12 say: rtl/rast/rast_gather.sv makes that list
// of the three kept corners (it sorts them from top to bottom, and in
// perspective makes S, T and Q of u, v and w), in 25 to 120 clocks from the
// write; then the two set-ups run and the drawing starts, as above. Between the two
// set-ups a triangle that goes round the unwanted way is dropped: nothing
// is drawn, no triangle counted. The parameter list is at its first word
// afterwards.
//
// Keep this in step with sw/host/raster.py and sim/models/raster_model.py.
//
// A write to any of these registers waits until the drawing, clearing or
// forgetting before it has finished (bus_ready stays low meanwhile), so
// triangles can be sent one after another without asking. Reads never wait. After reset: 320x240 at
// address 0, depth test and depth write on.
module rast_regs #(
    parameter int unsigned WIDTH  = 320,   // of the surface after reset
    parameter int unsigned HEIGHT = 240,
    parameter int unsigned AW     = 24,
    parameter int unsigned TB     = 8,     // the largest texture is 2**TB texels a side
    parameter int unsigned BLOCK  = 6,     // a texture's address is a multiple of 2**BLOCK
    parameter int unsigned PARAMS = 62,
    parameter int unsigned NW     = 8      // 2**NW corners are kept
) (
    input  logic                   clk,
    input  logic                   rst,        // synchronous, active high

    input  logic                   bus_valid,  // already qualified with this target's address range
    input  logic                   bus_write,
    input  logic [7:0]             bus_addr,
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [31:0]            bus_wdata,
    /* verilator lint_on UNUSEDSIGNAL */
    output logic                   bus_ready,
    output logic [31:0]            bus_rdata,

    input  logic                   working,    // drawing, clearing or forgetting
    input  logic [31:0]            fetches,    // blocks of texture fetched
    input  logic                   pixel_in,   // one clock each: a pixel has left the walk,
    input  logic                   pixel_out,  //   a pixel goes on to the memory,
    input  logic                   fetched,    //   a block of texture is fetched
    input  logic                   cache_busy, // the texture cache is fetching or forgetting
    output logic                   busy,       // from the clock after the write that started it,
                                               //   until the clock after `working` has ended

    output logic                   start,      // one clock: draw the triangle in `params`
    output logic                   clear,      // one clock: clear the depth buffer
    output logic                   tex_flush,  // one clock: forget the texture words that are kept
    output logic [16*PARAMS-1:0]   params,     // word k is params[16*k +: 16]

    output logic [AW-1:0]          dst_base,
    output logic [10:0]            dst_w,
    output logic [10:0]            dst_h,
    output logic [3:0]             dst_turns,  // for a surface in a texture's order: the shorter
                                               //   side's logarithm, rounded up
    output logic                   depth_test,
    output logic                   depth_write,
    output logic                   shade,
    output logic                   dither,
    output logic                   texture,
    output logic                   filter,
    output logic                   persp,
    output logic                   mip,
    output logic                   morton,     // the surface is in Morton order
    output logic                   fog,
    output logic                   trilin,     // with MIP levels: a mix of two levels
    output logic [15:0]            fog_color,
    output logic                   fog_we,     // one clock: write an entry of the fog table
    output logic [5:0]             fog_at,
    output logic [7:0]             fog_value,
    output logic [15:0]            color,
    output logic [AW-1:0]          tex_base,
    output logic [3:0]             tex_nu,     // the texture is 2**tex_nu texels wide
    output logic [3:0]             tex_nv,     //   and 2**tex_nv high,
    output logic                   tex_levels  //   and its smaller copies follow it
);
    localparam logic [7:0] A_CTRL     = 8'h00;
    localparam logic [7:0] A_DST_BASE = 8'h04;
    localparam logic [7:0] A_DST_SIZE = 8'h08;
    localparam logic [7:0] A_MODE     = 8'h0C;
    localparam logic [7:0] A_PARAM    = 8'h10;
    localparam logic [7:0] A_COLOR    = 8'h14;
    localparam logic [7:0] A_TEX_BASE = 8'h18;
    localparam logic [7:0] A_TEX_SIZE = 8'h1C;
    localparam logic [7:0] A_FETCHES  = 8'h20;
    localparam logic [7:0] A_COUNTERS = 8'h24;   // the first of them
    localparam logic [7:0] A_FOG_COLOR = 8'h3C;
    localparam logic [7:0] A_FOG_TABLE = 8'h40;
    localparam logic [7:0] A_CORNER_AT = 8'h44;
    localparam logic [7:0] A_CORNER    = 8'h48;
    localparam logic [7:0] A_KIND      = 8'h4C;
    localparam logic [7:0] A_DRAW      = 8'h50;
    localparam int unsigned COUNTERS  = 6;

    // The last word of the depth, of the colours, of the texture
    // coordinates and of Q, the first of the texture coordinates, and the
    // word for the MIP level.
    localparam logic [5:0] LAST_XY  = 6'd5;    // the last word of the corners, in a list from corners
    localparam logic [5:0] FIRST_Z  = 6'd19;
    localparam logic [5:0] LAST_Z   = 6'd24;
    localparam logic [5:0] LAST_RGB = 6'd42;
    localparam logic [5:0] LAST_Z_AT   = 6'd21;   // the same two in a list of values at the corners
    localparam logic [5:0] FIRST_RGB   = 6'd25;
    localparam logic [5:0] LAST_RGB_AT = 6'd30;
    localparam logic [5:0] FIRST_UV = 6'd43;
    localparam logic [5:0] LAST_UV  = 6'd54;
    localparam logic [5:0] LAST_Q   = 6'd60;
    localparam logic [5:0] LOD      = 6'd61;

    // An 11-bit size field, stopped at 1024.
    function automatic logic [10:0] size(input logic [10:0] field);
        return field[10] ? 11'd1024 : field;
    endfunction

    // A texture side's logarithm, stopped at the largest there is.
    function automatic logic [3:0] side(input logic [3:0] field);
        return (field > 4'(TB)) ? 4'(TB) : field;
    endfunction

    // The logarithm of a size, rounded up (0 for sizes 0 and 1): how many
    // bits its coordinates have. Rounded up and not down, so that the
    // shorter side's coordinate fits into the bits that take turns whatever
    // the size: then no two pixels of a surface share an address. (Rounded
    // down, x = 0 and x = 2 of a surface 3 wide were at one address, and the
    // second read the depth before the first had written it.)
    function automatic logic [3:0] log2(input logic [10:0] number);
        logic [3:0] n;
        n = 4'd0;
        for (int i = 0; i <= 9; i++) if (number > 11'(1 << i)) n = 4'(i + 1);
        return n;
    endfunction

    // The surface's sizes change only between drawings, and this is two
    // clocks behind them: the shorter side, then its logarithm. (In one
    // clock, the comparison, the choice and ten more comparisons were the
    // design's slowest path on three of eight placements.) Nobody sees the
    // delay: the engine looks at dst_turns from its first pixel on, eight
    // clocks or more after a write to RAST_DST_SIZE (the last parameter
    // word comes after that write, then `start`, then a row's preparation).
    logic [10:0] dst_short;

    always_ff @(posedge clk) begin
        dst_short <= (dst_w < dst_h) ? dst_w : dst_h;
        dst_turns <= log2(dst_short);
    end

    logic       corners;      // mode bit 11
    logic       values;       // mode bit 12
    wire        at_corners = corners && values;   // the list has the stepped values as they are at the corners

    logic [5:0] count;   // the place in the list of the next parameter word
    wire  [5:0] last = texture    ? (mip ? LOD : persp ? LAST_Q : LAST_UV)
                     : at_corners ? (shade ? LAST_RGB_AT : LAST_Z_AT)
                     :              (shade ? LAST_RGB : LAST_Z);

    // A parameter word is not written into the list straight from the bus:
    // "is this write taken?" comes late in the clock (it depends on who is
    // busy), and from it to the right 16 of 992 flip-flops is a long way.
    // So the word, its place and "write it" wait in registers for a clock,
    // and the drawing starts a clock later too, when the last word is in.
    logic        param_we;
    logic [5:0]  param_at;
    logic [15:0] param_word;
    logic        start_next;   // the last word has been taken: `start` in the next clock

    // A list from corners: the last word starts the set-up, not the
    // drawing. The set-up reads the corners from places 0 to 5 (it keeps
    // them: its own words go to the same places) and the height, and writes
    // words 0 to 18 by the way a word from the bus takes, through the
    // registers above. Its `done` comes after its last word, so that word
    // is in the list when `start` follows two clocks later.
    //
    // With the values at the corners too, the values' set-up comes between:
    // the edges' `done` starts it, and its own `done` starts the drawing. It
    // reads its corner words from the list and writes its six words a value
    // by the same way.
    logic        setup_go;     // the last word of a list from corners has been taken
    logic        setting_up;   // from that clock to the last set-up's `done`: one flip-flop for `busy`,
                               //   which is in the way of every write (the set-up's own `busy`
                               //   is a comparison of its state: 80.7 MHz in the worst of eight
                               //   placements when `busy` was made from that)
    /* verilator lint_off UNUSEDSIGNAL */
    logic        setup_busy;
    /* verilator lint_on UNUSEDSIGNAL */
    logic        setup_wr, setup_done, setup_none;
    logic [4:0]  setup_at;
    logic [15:0] setup_word;

    // What the edges' set-up hands to the values'.
    logic [95:0]        setup_kept;
    logic [31:0]        setup_area;
    logic               setup_left;
    logic [10:0]        setup_top;
    logic signed [15:0] setup_x;
    logic signed [16:0] setup_step;

    rast_setup u_setup (
        .clk,
        .rst,
        .go     (setup_go),
        .corners(params[16*6-1:0]),
        .height (dst_h),
        .busy   (setup_busy),
        .wr     (setup_wr),
        .wr_at  (setup_at),
        .wr_data(setup_word),
        .done   (setup_done),
        .none   (setup_none),
        .kept     (setup_kept),
        .area     (setup_area),
        .left     (setup_left),
        .top_row  (setup_top),
        .long_x   (setup_x),
        .long_step(setup_step)
    );

    logic        values_go;    // the edges' set-up is done and there is something to draw
    /* verilator lint_off UNUSEDSIGNAL */
    logic        values_busy;
    /* verilator lint_on UNUSEDSIGNAL */
    logic        values_wr, values_done;
    logic [5:0]  values_rd_at, values_at;
    logic [15:0] values_word;

    // (The list has 62 places and a place's number 6 bits.)
    wire [1023:0] params_and_more = {{(1024 - 16*PARAMS){1'b0}}, params};

    rast_values u_values (
        .clk,
        .rst,
        .go       (values_go),
        .shade,
        .texture,
        .persp,
        .corners  (setup_kept),
        .area     (setup_area),
        .left     (setup_left),
        .top_row  (setup_top),
        .long_x   (setup_x),
        .long_step(setup_step),
        .rd_at    (values_rd_at),
        .rd_data  (params_and_more[16*values_rd_at +: 16]),
        .wr       (values_wr),
        .wr_at    (values_at),
        .wr_data  (values_word),
        .busy     (values_busy),
        .done     (values_done)
    );

    // ---- kept corners, and triangles by their numbers ------------------------------------
    // The memory of corners is written through a register, like the list:
    // a word is there two clocks after its write, which is before anything
    // reads it (`gather` reads its first word four clocks after the write
    // that starts it, and writes wait while it works).
    logic [NW-1:0] corner_no;      // the corner that the next word written belongs to
    logic [3:0]    corner_word;    //   and the word within it
    wire  [3:0]    corner_last = texture ? (persp ? 4'd10 : 4'd8) : shade ? 4'd4 : 4'd2;
    logic          keep_we;
    logic [NW+3:0] keep_at;
    logic [15:0]   keep_word;

    logic [NW+3:0] kept_at;
    logic [15:0]   kept_word;

    ram_dual_clock #(.WIDTH(16), .DEPTH(1 << (NW + 4))) u_kept (
        .wr_clk (clk),
        .wr_en  (keep_we),
        .wr_addr(keep_at),
        .wr_data(keep_word),
        .rd_clk (clk),
        .rd_addr(kept_at),
        .rd_data(kept_word)
    );

    logic [1:0]      kind;         // RAST_KIND [1:0]: list, strip, fan
    logic [1:0]      cull;         // RAST_KIND [3:2]: leave out, and which
    logic [1:0]      seen;         // numbers there are for the next triangle: 0, 1 or 2
    logic [NW-1:0]   first_no;     // those two
    logic [NW-1:0]   second_no;
    logic            odd;          // a strip's every second triangle
    logic            waiting;      // a triangle has its numbers and waits for its level's word
    logic [3*NW-1:0] three;        // the triangle that is being made: its numbers, the first that came lowest
    logic            three_odd;    //   and whether it is a strip's every second one
    logic [15:0]     level;        //   and its level's word
    logic            by_numbers;   // the triangle in the set-ups came by numbers: set up from values at the corners

    // For timing, three things wait in registers of their own here:
    //  - A word written to RAST_DRAW: what it starts is worked out in the
    //    clock after the write (the bus comes from far away and late), and
    //    `setting_up` keeps other writes away for that clock.
    //  - The mode that a triangle's list is made in: a copy taken when the
    //    triangle starts, which it is safe to take, since the mode cannot
    //    change while busy. (The mode's own bits go to the engine as well,
    //    which is not near.)
    //  - The made list's words on their way to the list: they come straight
    //    out of the memory of corners, which is slow to give them.
    logic            draw_we;
    logic [15:0]     draw_word;
    logic            g_shade, g_texture, g_persp, g_mip;

    logic        gather_go, gather_wr, gather_done, gather_swapped;
    logic [5:0]  gather_at;
    logic [15:0] gather_word;
    logic        gather_wr_q, gather_done_q;
    logic [5:0]  gather_at_q;
    logic [15:0] gather_word_q;

    rast_gather #(.NW(NW)) u_gather (
        .clk,
        .rst,
        .go      (gather_go),
        .numbers (three),
        .shade   (g_shade),
        .texture (g_texture),
        .persp   (g_persp),
        .mip     (g_mip),
        .level,
        .rd_at   (kept_at),
        .rd_data (kept_word),
        .wr      (gather_wr),
        .wr_at   (gather_at),
        .wr_data (gather_word),
        .done    (gather_done),
        .swapped (gather_swapped)
    );

    // Left out: the corners, as their numbers came, go round the way that
    // RAST_KIND does not want. The edges' set-up has the way round of the
    // sorted three (`left`: not clockwise); the sort and the strip each may
    // have turned it over.
    wire left_out = by_numbers && cull[0] && ((setup_left ^ gather_swapped ^ three_odd) == cull[1]);

    // `start`, `clear` and `tex_flush` are registers, so the rest sees them
    // one clock after the write (`start` two); `busy` covers those clocks too. `working` is gathered
    // from all over the rasteriser (the depth buffer's part of it sits among
    // 75 block RAMs), so it goes through a flip-flop of its own here before
    // it travels on to the bus and to the rest of the system.
    logic working_q;

    // RAST_DRAW's word with bit 15: the numbers before it do not count.
    wire [1:0] seen_now = draw_word[15] ? 2'd0 : seen;
    wire       odd_now  = !draw_word[15] && odd;

    assign busy      = working_q || start_next || start || clear || tex_flush || setting_up;
    assign bus_ready = !(bus_write && busy);

    always_ff @(posedge clk) working_q <= !rst && (working || start_next || start || clear || tex_flush || setting_up);

    // The counters. What they count comes from all over the rasteriser,
    // so each event waits in a flip-flop here first: counting is then a
    // clock late, which nobody notices (a read after the drawing has ended
    // finds `busy` still set for that clock).
    logic [COUNTERS-1:0]       event_q;
    logic [COUNTERS-1:0][31:0] counter;
    logic                      zero;       // one clock: all counters to 0

    always_ff @(posedge clk) begin
        event_q <= {cache_busy, working_q, fetched, pixel_out, pixel_in, start};
        for (int n = 0; n < COUNTERS; n++)
            if (rst || zero)     counter[n] <= '0;
            else if (event_q[n]) counter[n] <= counter[n] + 32'd1;
    end

    always_ff @(posedge clk) begin
        start_next <= 1'b0;
        start      <= start_next && !rst;
        clear      <= 1'b0;
        tex_flush  <= 1'b0;
        zero       <= 1'b0;
        fog_we     <= 1'b0;
        param_we   <= 1'b0;
        setup_go   <= 1'b0;
        values_go  <= 1'b0;
        gather_go  <= 1'b0;
        keep_we    <= 1'b0;
        draw_we    <= 1'b0;
        gather_wr_q   <= gather_wr && !rst;
        gather_at_q   <= gather_at;
        gather_word_q <= gather_word;
        gather_done_q <= gather_done && !rst;
        if (param_we) params[16*param_at +: 16] <= param_word;
        // A word on its way into the list: from one of the three that make
        // words here, or else from the bus (never both: `busy` keeps the
        // bus's away; and never two of the three: one runs after the
        // other). What the word is and where it goes are taken in every
        // clock, word or no word: so they do not wait for the bus's write
        // to be decoded, which comes late, and `param_we` alone does.
        // The same holds for a corner's word and for RAST_DRAW's.
        param_at   <= setup_wr ? 6'(setup_at) : values_wr ? values_at : gather_wr_q ? gather_at_q : count;
        param_word <= setup_wr ? setup_word : values_wr ? values_word : gather_wr_q ? gather_word_q : bus_wdata[15:0];
        keep_at    <= {corner_no, corner_word};
        keep_word  <= bus_wdata[15:0];
        if (!draw_we) draw_word <= bus_wdata[15:0];     // (in the clock after its write it is looked at, below)
        if (setup_wr || values_wr || gather_wr_q) param_we <= 1'b1;
        // The list of a triangle by numbers is made: on to the edges' set-up.
        if (gather_done_q && !rst) setup_go <= 1'b1;
        // A word written to RAST_DRAW, in the clock after its write: a
        // number, or the level's word of the triangle that has its numbers.
        if (draw_we && !rst) begin
            setting_up <= 1'b0;                     // unless a triangle starts, below
            if (waiting || seen_now == 2'd2) begin
                if (waiting) level <= draw_word;
                if (waiting || !(texture && mip)) begin
                    count      <= '0;
                    by_numbers <= 1'b1;
                    {g_shade, g_texture, g_persp, g_mip} <= {shade, texture, persp, mip};
                    {gather_go, setting_up} <= 2'b11;
                end
            end
            if (waiting) begin
                waiting <= 1'b0;
            end else if (seen_now != 2'd2) begin
                if (seen_now == 2'd0) first_no  <= draw_word[NW-1:0];
                else                  second_no <= draw_word[NW-1:0];
                seen <= seen_now + 2'd1;
                odd  <= odd_now;
            end else begin                          // the third: a triangle
                three     <= {draw_word[NW-1:0], second_no, first_no};
                three_odd <= odd_now;
                unique case (kind)
                    2'd1: begin                         // a strip: the last two go on, turned over
                        first_no  <= second_no;
                        second_no <= draw_word[NW-1:0];
                        odd       <= !odd_now;
                    end
                    2'd2: second_no <= draw_word[NW-1:0];       // a fan: the first and the last go on
                    default: seen <= 2'd0;                      // a list: none does
                endcase
                waiting <= texture && mip;
            end
        end
        // The edges' set-up is done: nothing to draw, or on to the values'
        // set-up, or to the drawing. The values' is done: the drawing.
        if (setup_done && !rst) begin
            if (setup_none || left_out)        setting_up <= 1'b0;
            else if (at_corners || by_numbers) values_go  <= 1'b1;
            else begin
                setting_up <= 1'b0;
                start_next <= 1'b1;
            end
        end
        if (values_done && !rst) begin
            setting_up <= 1'b0;
            start_next <= 1'b1;
        end
        if (rst) begin
            count       <= '0;
            corners     <= 1'b0;
            values      <= 1'b0;
            setting_up  <= 1'b0;
            by_numbers  <= 1'b0;
            draw_we     <= 1'b0;
            corner_no   <= '0;
            corner_word <= '0;
            kind        <= '0;
            cull        <= '0;
            seen        <= '0;
            odd         <= 1'b0;
            waiting     <= 1'b0;
            dst_base    <= '0;
            dst_w       <= 11'(WIDTH);
            dst_h       <= 11'(HEIGHT);
            depth_test  <= 1'b1;
            depth_write <= 1'b1;
            shade       <= 1'b0;
            dither      <= 1'b0;
            texture     <= 1'b0;
            filter      <= 1'b0;
            persp       <= 1'b0;
            mip         <= 1'b0;
            morton      <= 1'b0;
            fog         <= 1'b0;
            trilin      <= 1'b0;
            fog_color   <= '0;
            color       <= '0;
            tex_base    <= '0;
            tex_nu      <= '0;
            tex_nv      <= '0;
            tex_levels  <= 1'b0;
        end else if (bus_valid && bus_write && !busy) begin
            unique case (bus_addr)
                A_CTRL: begin
                    clear     <= bus_wdata[0];
                    tex_flush <= bus_wdata[1];
                    zero      <= bus_wdata[2];
                    count     <= '0;
                end
                A_DST_BASE: dst_base <= bus_wdata[AW-1:0];
                A_DST_SIZE: begin
                    dst_w <= size(bus_wdata[10:0]);
                    dst_h <= size(bus_wdata[26:16]);
                end
                A_MODE:  {values, corners, trilin, fog, morton, mip, persp, filter, texture, dither, shade, depth_write, depth_test}
                             <= bus_wdata[12:0];
                A_FOG_COLOR: fog_color <= bus_wdata[15:0];
                A_FOG_TABLE: begin
                    fog_we    <= 1'b1;
                    fog_at    <= bus_wdata[13:8];
                    fog_value <= bus_wdata[7:0];
                end
                A_COLOR: color <= bus_wdata[15:0];
                A_TEX_BASE: tex_base <= {bus_wdata[AW-1:BLOCK], BLOCK'(0)};
                A_TEX_SIZE: begin
                    tex_nu     <= side(bus_wdata[3:0]);
                    tex_nv     <= side(bus_wdata[7:4]);
                    tex_levels <= bus_wdata[8];
                end
                A_PARAM: begin
                    param_we   <= 1'b1;
                    if (count >= last) begin
                        count      <= '0;
                        by_numbers <= 1'b0;
                        if (corners) {setup_go, setting_up} <= 2'b11;
                        else         start_next <= 1'b1;
                    end else if (count == LAST_XY && corners) begin
                        count <= FIRST_Z;
                    end else if (count == LAST_Z_AT && at_corners) begin
                        count <= shade ? FIRST_RGB : FIRST_UV;
                    end else if (count == LAST_RGB_AT && at_corners) begin
                        count <= FIRST_UV;
                    end else if (count == LAST_Z && !shade) begin
                        count <= FIRST_UV;
                    end else if (count == LAST_UV && !persp) begin
                        count <= LOD;
                    end else begin
                        count <= count + 6'd1;
                    end
                end
                A_CORNER_AT: begin
                    corner_no   <= bus_wdata[NW-1:0];
                    corner_word <= 4'd0;
                end
                A_CORNER: begin
                    keep_we   <= 1'b1;
                    if (corner_word >= corner_last) begin
                        corner_no   <= corner_no + NW'(1);
                        corner_word <= 4'd0;
                    end else if (corner_word == 4'd2 && !shade) begin
                        corner_word <= 4'd5;
                    end else begin
                        corner_word <= corner_word + 4'd1;
                    end
                end
                A_KIND: begin
                    {cull, kind} <= bus_wdata[3:0];
                    seen         <= 2'd0;
                    odd          <= 1'b0;
                    waiting      <= 1'b0;
                end
                A_DRAW: begin                       // (looked at in the next clock, above)
                    draw_we    <= 1'b1;
                    setting_up <= 1'b1;
                end
                default: ;
            endcase
        end
    end

    always_comb begin
        unique case (bus_addr)
            A_CTRL:     bus_rdata = {31'd0, busy};
            A_DST_BASE: bus_rdata = 32'(dst_base);
            A_DST_SIZE: bus_rdata = {5'd0, dst_h, 5'd0, dst_w};
            A_MODE:     bus_rdata = {19'd0, values, corners, trilin, fog, morton, mip, persp, filter, texture, dither, shade,
                                     depth_write, depth_test};
            A_FOG_COLOR: bus_rdata = {16'd0, fog_color};
            A_PARAM:    bus_rdata = {26'd0, count};
            A_CORNER_AT: bus_rdata = {20'd0, corner_word, 8'(corner_no)};
            A_KIND:     bus_rdata = {28'd0, cull, kind};
            A_COLOR:    bus_rdata = {16'd0, color};
            A_TEX_BASE: bus_rdata = 32'(tex_base);
            A_TEX_SIZE: bus_rdata = {23'd0, tex_levels, tex_nv, tex_nu};
            A_FETCHES:  bus_rdata = fetches;
            default:    bus_rdata = '0;
        endcase
        for (int n = 0; n < COUNTERS; n++)
            if (bus_addr == A_COUNTERS + 8'(4 * n)) bus_rdata = counter[n];
    end
endmodule
