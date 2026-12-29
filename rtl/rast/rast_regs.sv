// Registers of the rasteriser, a target on the register bus.
//
//   +0x00 RAST_CTRL      write  [0] clear the depth buffer: every word to
//                               RAST_DEPTH's clear value ("far" after reset);
//                               [1] flush the texture cache
//                               (rtl/rast/rast_cache.sv): after writing to
//                               where a texture is;
//                               [2] set the counters at +0x24 to +0x38 to 0;
//                               any write also starts the parameter list afresh
//                        read   [0] busy
//   +0x04 RAST_DST_BASE  [23:0] memory word address of the destination surface
//   +0x08 RAST_DST_SIZE  [26:16] its height, [10:0] its width, in pixels; at most 1024
//   +0x0C RAST_MODE      [0] depth test: draw a pixel only if its depth passes
//                            the depth compare function against the depth
//                            buffer's value there (RAST_DEPTH; after reset:
//                            only if it is nearer)
//                        [1] depth write: the depth of a pixel that passes goes
//                            into the buffer
//                        [2] shading: red, green and blue change across the
//                            triangle (else every pixel has RAST_COLOR)
//                        [3] dithering
//                        [4] texture: the colour is multiplied by the texture's
//                        [5] bilinear filtering of the four texels around, not the nearest
//                        [6] perspective: with texture, the texture coordinates
//                            are divided out per pixel (rtl/rast/rast_persp.sv)
//                        [7] mip levels: with texture, each pixel is drawn from
//                            the mip level of the texture that fits its
//                            size on the screen (if the texture has them)
//                        [8] the surface is in Morton order, as textures
//                            are: pixel (x, y) is at RAST_DST_BASE + the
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
//                        [10] with mip levels: trilinear filtering, each
//                            pixel from two levels, its own and the next;
//                            such pixels take two clocks each
//                        [11] triangle setup: the parameter list has the
//                            triangle's three vertices, their positions and
//                            then each vertex attribute (depth, colour,
//                            texture coordinates), and the edge parameters,
//                            start values and gradients are worked out
//                            here: see below
//                        [12] vertex alpha, with shading: the vertices'
//                            colours have an alpha, which a pixel's alpha is
//                            multiplied by (docs/vertex-alpha.md). Only for
//                            triangles that go through triangle setup. (In
//                            version 1 it was attribute setup, and bit 11
//                            edge setup alone)
//                        [13] two textures, with bit 4: each vertex has a
//                            second pair of texture coordinates (u2 and
//                            v2), and the list 12 words more. A pixel's
//                            texture colour is then made of two, this one's
//                            and that of the texture at +0x78, and it
//                            takes a clock more. The texture cache is split:
//                            half of it for each of the two
//                        [14] colour and alpha in perspective, with bits 2
//                            and 6: divided per pixel like the texture
//                            coordinates (docs/perspective-colour.md). For
//                            indexed triangles only, with texture or
//                            without; it does nothing to another
//   +0x10 RAST_PARAM     write  [15:0] the next parameter word of a triangle;
//                               the last one starts the drawing
//                        read   [6:0] the place of the next word
//   +0x14 RAST_COLOR     [15:0] the colour of triangles drawn without shading
//   +0x18 RAST_TEX_BASE  [23:6] memory word address of the texture that
//                               triangles are drawn with: a multiple of 64
//                               (bits 5:0 are not kept)
//   +0x1C RAST_TEX_SIZE  [3:0] its width is 2**this, [7:4] its height
//                              2**this (each: above the largest there is, is
//                              taken as the largest)
//                        [8] and has its mip levels, which follow it in the
//                            memory: each half as wide and half as high as
//                            the one before, but not less than 1, down to
//                            one word
//                        [10:9] the texel format: 0 RGB565; 1 ARGB1555 (bit
//                            15 alpha, then 5 bits each); 2 ARGB4444 (4 bits
//                            each, alpha on top; 3 is taken for 2). A
//                            texture with alpha gives each pixel an alpha:
//                            see RAST_BLEND
//                        [11] u is clamped at the texture's edges: a pixel
//                            beyond an edge gets the texel at that edge, and
//                            bilinear filtering does not mix in the texel
//                            at the opposite edge. Without: u wraps around,
//                            the texture repeats
//                        [12] the same for v
//   +0x20 RAST_TEX_FETCHES read  how many blocks of 64 texture words have been
//                               fetched from the memory since the last
//                               flush of the texture cache (or reset)
//
// Counters, for finding out where the time goes. Read only; 32 bits, and
// they wrap around; all six are set to 0 by reset and by CTRL bit 2:
//   +0x24 RAST_TRIANGLES   triangles started
//   +0x28 RAST_PIXELS      pixels that the walk has sent off: those of a
//                          triangle that are on the surface
//   +0x2C RAST_WRITTEN     of those, the ones written to the memory (the
//                          others failed the depth test, or were drawn
//                          with "depth only")
//   +0x30 RAST_FETCHED     blocks of texture fetched from the memory
//   +0x34 RAST_CLOCKS      clocks in which the rasteriser was busy: drawing,
//                          clearing the depth buffer, fetching or flushing
//   +0x38 RAST_CACHE_CLOCKS  of those, the clocks in which the texture cache
//                          was fetching or flushing, and no pixel moved
//                          past it
//
//   +0x3C RAST_FOG_COLOR [15:0] the colour of the fog
//   +0x40 RAST_FOG_TABLE write  [13:8] an entry of the fog table, [7:0] the
//                               amount of fog at depth entry * 1024: 0 none,
//                               255 nothing but fog. Reads as 0; a reset does
//                               not clear the table
//
//
// The vertex buffer, and indexed triangles (docs/vertex-buffer.md):
//   +0x44 RAST_VTX_ADDR  write  [7:0] the index of the vertex whose first
//                               word is written next
//                        read   [7:0] that index, [11:8] the word within it
//   +0x48 RAST_VTX_DATA  write  [15:0] the next word of that vertex; after
//                               its last the next vertex's first
//   +0x4C RAST_PRIM      [1:0] primitive topology, how the indices written
//                              to RAST_INDEX make triangles: 0 (and 3) every
//                              three are one (a triangle list); 1 each with
//                              the two before it (a triangle strip); 2 each
//                              with the first and the one before it (a
//                              triangle fan)
//                        [2]   back-face culling: triangles are culled by
//                              their winding on the screen, in index order
//                              (a strip's every second triangle counts the
//                              other way round)
//                        [3]   which: 0 those that go clockwise, 1 the others
//                        A write is a primitive restart: indices before it
//                        are dropped.
//   +0x50 RAST_INDEX     write  [7:0] the index of a vertex; [15] primitive
//                               restart with this one. The index that completes
//                               a triangle starts it.
//                               (Any write here is followed by a busy clock or
//                               two, in which the word is looked at.)
//
// Depth state:
//   +0x54 RAST_DEPTH     [15:0]  the depth clear value: what RAST_CTRL bit 0
//                                sets every word of the depth buffer to.
//                                After reset 0xFFFF, the farthest
//                        [18:16] the depth compare function. With the depth
//                                test on, a pixel passes if its depth is
//                                [16] less than (nearer), [17] equal to,
//                                [18] greater than the depth buffer's value:
//                                0 never, 1 less (after reset), 2 equal,
//                                3 less or equal, 4 greater, 5 not equal,
//                                6 greater or equal, 7 always. (A smaller
//                                depth is nearer. A pixel beyond the depth
//                                buffer's words fails with the test on,
//                                whatever the function.)
//                        [19]    depth only: a pixel that passes writes its
//                                depth (if depth write is on) and not its
//                                colour: the surface is left as it is
//
// Blend state:
//   +0x58 RAST_BLEND     [7:0]   the constant alpha. A pixel's alpha is this
//                                (255 after reset), with texture times the
//                                texture's alpha there, where 255 stands
//                                for 1. It is how much of a blended pixel's
//                                own colour goes in, 0 none, 255 all, and
//                                what the alpha test looks at
//                        [8]     alpha blending: the pixel is mixed with what
//                                the memory has at its place, its alpha of it
//                                and the rest of what is there
//                                (rtl/rast/rast_blend.sv)
//                        [10:9]  with [8], the blend mode:
//                                0 alpha blending, as above
//                                1 additive: its alpha of the pixel is added
//                                  to what is there
//                                2 multiplying: what is there times the
//                                  pixel (the alpha is not used)
//                                3 premultiplied alpha: the pixel as it is,
//                                  plus the rest of its alpha of what is
//                                  there. Such a pixel is not put in fog
//   +0x5C RAST_ALPHA_TEST [7:0]  the alpha reference value
//                        [10:8]  the alpha compare function: a pixel is drawn
//                                only if its alpha is [8] less than, [9] equal
//                                to, [10] greater than the reference value
//                                (the same eight functions as the depth's;
//                                7, always, after reset). A pixel that fails
//                                writes nothing: no colour, no depth
//
// The scissor rectangle: pixels are drawn only inside it (and on the
// surface). After reset it is 0, 0 to 1024, 1024: everything.
//   +0x60 RAST_SCISSOR_MIN [10:0] its left column, [26:16] its top row
//   +0x64 RAST_SCISSOR_MAX [10:0] the first column right of it, [26:16] the
//                                first row below it
// A triangle is set up and counted whatever the rectangle is; rows and
// pixels outside it are stepped over, as those off the surface are. The
// depth buffer's clear is not held to it.
//
// What the design is and has: read only, a write does nothing. A design
// from before these registers reads 0 in all three.
//   +0x68 RAST_CAPS      [31:24] the version of what the registers, the
//                                parameter words and the commands mean: 2.
//                                It goes up when one of them changes its
//                                meaning; a new capability alone does not
//                                change it. (2: RAST_MODE bit 11 alone is
//                                triangle setup; with it, and
//                                after an index, no triangle LOD is sent)
//                        [23:0]  a bit for each capability that a design
//                                might not have:
//                                [0] edge setup and [1] attribute setup:
//                                    together triangle setup (RAST_MODE
//                                    bit 11)
//                                [2] the vertex buffer, indexed triangles
//                                    and culling (+0x44 to +0x50)
//                                [3] RAST_DEPTH   [4] RAST_BLEND
//                                [5] RAST_ALPHA_TEST and texel formats
//                                    with alpha
//                                [6] the scissor rectangle
//                                [7] clamped texture coordinates
//                                [8] the multiplying and the premultiplied
//                                    blend modes (RAST_BLEND bit 10)
//                                [9] a second texture on a pixel (RAST_MODE
//                                    bit 13, +0x78, +0x7C)
//                                [10] mip levels and trilinear filtering for
//                                    the second texture (+0x7C bits 8 and 17,
//                                    +0x80 bits 28 to 16)
//                                [11] vertex alpha (RAST_MODE bit 12)
//                                [12] RAST_COMBINE (+0x84)
//                                [13] two textures mixed by an alpha
//                                (RAST_TEX2_SIZE bit 16)
//                                [14] colour and alpha in perspective
//                                (RAST_MODE bit 14)
//   +0x6C RAST_LIMITS    sizes, each the power of two it is:
//                        [3:0]   the largest texture's side
//                        [7:4]   the blocks the texture cache keeps
//                        [11:8]  the vertices of the vertex buffer
//                        [15:12] the words that a texture's address is a
//                                multiple of
//   +0x70 RAST_DEPTH_WORDS       the words of the depth buffer
//
// The second texture (RAST_MODE bit 13; docs/two-textures.md):
//   +0x78 RAST_TEX2_BASE [23:6] its address, as RAST_TEX_BASE
//   +0x7C RAST_TEX2_SIZE [3:0], [7:4], [10:9], [11], [12] its width, height,
//                              texel format and clamping, as in
//                              RAST_TEX_SIZE. Its alpha is not used
//                        [8]   its mip levels follow it, as in
//                              RAST_TEX_SIZE (docs/second-texture-mip-levels.md)
//                        [13]  bilinear filtering of this one (RAST_MODE bit
//                              5 is the first one's alone)
//                        [15:14] the combine mode: how red, green and blue
//                              of the first texture, a, and of this one, b,
//                              become one colour:
//                                0 modulate      a * (b + 1) / 256
//                                1 modulate 2x   a * (b + 1) / 128
//                                2 add           a + b
//                                3 add signed    a + b - 128
//                              rounded down, stopped at 0 and at 255
//                        [16]  with [15:14], the combine mode: the two are
//                              mixed, by the vertices' alpha or, with [14],
//                              by the second texture's. [15] is nothing then
//                        [17]  trilinear filtering of this one (RAST_MODE bit
//                              10 is the first one's alone)
// (+0x74 is not used: it is kept for a depth bias.)
//
// Mip levels (RAST_MODE bit 7; docs/triangle-lod.md):
//   +0x80 RAST_TEX_LOD   [11:0] signed, sixteenths of a level: the LOD bias. It
//                              is added to the triangle LOD that triangle
//                              setup makes: above 0 smaller levels, below 0
//                              larger ones
//                        [12]  a fixed level instead: [11:0] is the LOD of
//                              every pixel, however near or far, whichever
//                              way the triangle comes
//                        [27:16], [28] the same two for the second texture. (In
//                              a list without triangle setup there is no
//                              triangle LOD for it: it is drawn from level
//                              0, or from the fixed level)
//   +0x84 RAST_COMBINE   [2:0] the colour combine mode: how a pixel's texture
//                              colour (the two textures' together) and its
//                              own colour make one: 0 modulate, 1 modulate
//                              2x, 2 add, 3 add signed, 4 to 7 decal (by
//                              the first texture's alpha). Only with texture
//                        [4]   the texture's alpha is not a factor of the
//                              pixel's alpha
//                        [5]   the vertices' alpha is not
//
// The parameter words, in order (sim/models/raster_model.py says what the
// rasteriser does with them, and has the same list as P_ names):
//    0       [0] direction: 0 the long edge is the left one, 1 the right one
//    1       first row
//    2, 3    rows along the first short edge; rows along the second
//    4..8    the long edge:         x in the first row, step, remainder, n, d
//    9..13   the first short edge:  the same
//   14..18   the second short edge: the same, in its own first row
//   19..24   depth: at the first pixel; gradient per row; gradient per pixel
//            (two words each, low half first: 16.16 fixed point)
//   25..42   with shading only: red, green, blue, six words each like depth
//   43..54   with texture only: u, v, six words each like depth, in texels;
//            with perspective they are S and T (u/w and v/w), 32 bits each
//   55..60   with texture and perspective only: Q (1/w), six words, 32 bits
//   61       with texture and mip levels only: the triangle LOD (signed, in
//            sixteenths of a level)
//   62..73   with two textures only: u2, v2 (with perspective S2 and T2, over
//            the same w), six words each like u and v
// Words that the mode leaves out are not sent: after word 24 comes word 43 if
// shading is off; after word 54 without perspective, and after word 60, comes
// word 61, or word 62 without mip levels. The list ends with the last word the
// mode has (24, 42, 54, 60, 61, or 73 with two textures), or any
// word after that one (if the mode was changed within a list).
// RAST_PARAM reads as the number of the word that comes next.
//
// With mode bit 11 (triangle setup) the list has the three vertices. It begins
// with their positions, in place of words 0 to 18: x and y of the top vertex,
// of the middle one and of the bottom one, in sixteenths of a pixel, signed
// (top to bottom by y; two with the same y in either order). Then each vertex
// attribute follows as it is at the three vertices (top, middle, bottom), in
// the places where an attribute's six words begin:
//    0..5    the positions
//   19..21   depth, a word a vertex
//   25..30   with shading: a vertex's red in the upper half of a word and
//            green in the lower, then blue in the lower half of the next
//   43..54   with texture: u (or S) at the three vertices, 32 bits each, low
//            half first, signed; then v (or T) the same
//   55..60   with perspective: Q the same, not signed
//   62..73   with two textures: u2 (or S2) at the three vertices, then v2 (or
//            T2), like u and v
// After word 5 comes word 19; after word 21 comes 25, or 43 without shading,
// or the end; after 30 comes 43 or the end. There is no word 61: the triangle
// LOD is made here (rtl/rast/rast_triangle_lod.sv, beside edge setup), and after
// word 54 or 60 comes word 62 or the end.
//
// When the list is complete, rtl/rast/rast_edge_setup.sv makes words 0 to 18
// from the positions, in about 150 clocks. The triangle is rejected (nothing
// is drawn, and no triangle counted) if the vertices are not in order, if no
// row's centre on the surface is between the top and the bottom one, or if
// the three are on one line (a degenerate triangle). Otherwise
// rtl/rast/rast_attr_setup.sv then makes each attribute's six words from its
// three (28 clocks for the first attribute and 6 for each one more), and the
// drawing starts.
//
// A vertex is 16 words in a vertex buffer of 256 vertices (four block RAMs):
//    0, 1    x and y, sixteenths of a pixel, signed
//    2       depth
//    3, 4    with shading: red and green in one word, blue in the next
//    5..8    with texture: u and v in texels, 32 bits each, low half first
//    9, 10   with texture and perspective: 1/w, 32 bits, not signed; and
//            without texture with colour in perspective
//   11..14   with two textures: u2 and v2, like u and v
// The words written to RAST_VTX_DATA are those that the mode has at each
// word, in this order: after word 2 comes word 5 if shading is off, after
// word 8 comes word 11 if perspective is off, after word 4 word 9 with colour
// in perspective and no texture, and a vertex ends with the last
// word the mode has (2, 4, 8, 10, or 14 with two textures), or any word after
// that one. What a vertex holds before it is written is not defined:
// reset does not clear the vertex buffer.
//
// An indexed triangle is drawn as a list of three vertices, whatever mode
// bit 11 says: rtl/rast/rast_prim_assembly.sv (primitive assembly) makes that
// list of three vertices in the vertex buffer (it sorts them from top to
// bottom, and in perspective makes S, T and Q of u, v and 1/w, and with mode
// bit 14 the colours times Q), in 25 to 170 clocks from the write; then edge setup and attribute setup run and the
// drawing starts, as above. A triangle with the unwanted winding is culled
// ten clocks into edge setup, as soon as its winding is known: nothing is
// drawn, no triangle counted. The parameter list is at its first word
// afterwards.
//
// Keep this in step with sw/host/raster.py and sim/models/raster_model.py.
//
// Which writes wait, and for what (bus_ready stays low meanwhile), so that
// triangles can be sent one after another without asking. Reads never wait.
//
//   RAST_PARAM, RAST_PRIM, RAST_INDEX       until triangle setup is free: the triangle before it has been set up
//                                           and its drawing has begun
//   RAST_VTX_ADDR, RAST_VTX_DATA            until primitive assembly has read the vertices of the triangle before it
//   every other register (the state, and    until everything before it has finished: setup, drawing, clearing,
//   RAST_CTRL)                              flushing
//
// So the next triangle is set up while one is drawn, and one more waits, set
// up, for the drawing to end; the state never changes under a triangle, and a
// write to RAST_CTRL (0 will do) still waits for everything. `busy` is the
// whole: the 2D accelerator and the PC's memory accesses wait for that.
// After reset: 320x240 at address 0, depth test and depth write on.
module rast_regs #(
    parameter int unsigned WIDTH  = 320,   // of the surface after reset
    parameter int unsigned HEIGHT = 240,
    parameter int unsigned AW     = 24,
    parameter int unsigned TB     = 8,     // the largest texture is 2**TB texels a side
    parameter int unsigned BLOCK  = 6,     // a texture's address is a multiple of 2**BLOCK
    parameter int unsigned PARAMS = 80,
    parameter int unsigned IW     = 8,     // the vertex buffer holds 2**IW vertices
    parameter int unsigned DEPTH_WORDS = 320 * 240,   // for RAST_DEPTH_WORDS
    parameter int unsigned CACHE_SETS  = 10           // for RAST_LIMITS: the texture cache keeps 2**CACHE_SETS blocks
) (
    input  logic                   clk,
    input  logic                   rst,        // synchronous, active high

    input  logic                   bus_valid,  // already qualified with this target's address range
    input  logic                   bus_write,
    input  logic [7:0]             bus_addr,
    input  logic [1:0]             bus_kind,   // with the address: what a write to it waits for (rtl/rast/rast_write_kind.sv)
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [31:0]            bus_wdata,
    /* verilator lint_on UNUSEDSIGNAL */
    output logic                   bus_ready,
    output logic [31:0]            bus_rdata,

    input  logic                   working,    // drawing, clearing or flushing
    input  logic [31:0]            fetches,    // blocks of texture fetched
    input  logic                   pixel_in,   // one clock each: a pixel has left the walk,
    input  logic                   pixel_out,  //   a pixel goes on to the memory,
    input  logic                   fetched,    //   a block of texture is fetched
    input  logic                   cache_busy, // the texture cache is fetching or flushing
    output logic                   busy,       // from the clock after the write that started it,
                                               //   until the clock after `working` has ended

    output logic                   start,      // one clock: draw the triangle in `params`, which has another's words soon after
    output logic                   clear,      // one clock: clear the depth buffer
    output logic                   tex_flush,  // one clock: flush the texture cache
    output logic [16*PARAMS-1:0]   params,     // word k is params[16*k +: 16]

    output logic [AW-1:0]          dst_base,
    output logic [10:0]            dst_w,
    output logic [10:0]            clip_x0,    // where pixels are drawn: the scissor rectangle,
    output logic [10:0]            clip_x1,    //   as far as it is on the surface (columns
    output logic [10:0]            clip_y0,    //   clip_x0 to clip_x1 - 1, rows clip_y0 to
    output logic [10:0]            clip_y1,    //   clip_y1 - 1)
    output logic [3:0]             dst_turns,  // for a surface in Morton order: the shorter
                                               //   side's logarithm, rounded up
    output logic                   depth_test,
    output logic                   depth_write,
    output logic [2:0]             depth_func,  // RAST_DEPTH [18:16]
    output logic                   depth_only,  // RAST_DEPTH [19]
    output logic [15:0]            depth_clear, // RAST_DEPTH [15:0]: what a clear sets the depth buffer to
    output logic                   shade,
    output logic                   vtx_alpha,  // the triangle that is drawn has an alpha from its vertices
    output logic                   persp_color, // its colour (and that alpha) are in perspective
    output logic                   dither,
    output logic                   texture,
    output logic                   filter,
    output logic                   persp,
    output logic                   mip,
    output logic                   morton,     // the surface is in Morton order
    output logic                   fog,
    output logic                   trilin,     // with mip levels: trilinear filtering
    output logic                   lod_fixed,  // RAST_TEX_LOD [12]: a fixed level,
    output logic signed [11:0]     tex_lod,    //   [11:0] which, or the LOD bias
    output logic                   lod2_fixed, //   [28], [27:16] the same for the second texture
    output logic signed [11:0]     tex2_lod,
    output logic                   blend,       // RAST_BLEND [8]: mix pixels with what is in the memory,
    output logic [1:0]             blend_mode,  //   [10:9] the blend mode
    output logic [7:0]             alpha,       //   [7:0]: the constant alpha
    output logic [2:0]             alpha_func,  // RAST_ALPHA_TEST [10:8]
    output logic [7:0]             alpha_ref,   //   [7:0]
    output logic [15:0]            fog_color,
    output logic                   fog_we,     // one clock: write an entry of the fog table
    output logic [5:0]             fog_at,
    output logic [7:0]             fog_value,
    output logic [15:0]            color,
    output logic [AW-1:0]          tex_base,
    output logic [3:0]             tex_nu,     // the texture is 2**tex_nu texels wide
    output logic [3:0]             tex_nv,     //   and 2**tex_nv high,
    output logic                   tex_levels, //   and its mip levels follow it
    output logic [1:0]             tex_format, // its texels: 0 RGB565, 1 ARGB1555, 2 or 3 ARGB4444
    output logic [1:0]             tex_clamp,  // RAST_TEX_SIZE [12:11]: u, v clamped at the texture's edges
    output logic [2:0]             color_combine,  // RAST_COMBINE [2:0]: how the texture is combined with the pixel's own colour,
    output logic                   no_tex_alpha,   //   [4]: the texture's alpha is left out of the pixel's,
    output logic                   no_vtx_alpha,   //   [5]: the vertices' is
    output logic                   two_tex,    // with `texture`: there is a second texture too,
    output logic [AW-1:0]          tex2_base,  //   and this is said of it:
    output logic [3:0]             tex2_nu,    //   as of the first,
    output logic [3:0]             tex2_nv,
    output logic [1:0]             tex2_format,
    output logic [1:0]             tex2_clamp,
    output logic                   tex2_filter,  // it is filtered,
    output logic [2:0]             tex2_combine, // how the two are combined (RAST_TEX2_SIZE [16:14]),
    output logic                   tex2_levels, // its mip levels follow it,
    output logic                   tex2_trilin, //   and it has trilinear filtering;
    output logic [15:0]            second_lod  // and its triangle LOD, which has no place in `params`
);
    logic [10:0] dst_h;     // the surface's height: for edge setup, and for what the scissor leaves (clip_y1)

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
    localparam logic [7:0] A_VTX_ADDR = 8'h44;
    localparam logic [7:0] A_VTX_DATA    = 8'h48;
    localparam logic [7:0] A_PRIM      = 8'h4C;
    localparam logic [7:0] A_INDEX      = 8'h50;
    localparam logic [7:0] A_DEPTH      = 8'h54;
    localparam logic [7:0] A_BLEND      = 8'h58;
    localparam logic [7:0] A_ALPHA_TEST = 8'h5C;
    localparam logic [7:0] A_SCISSOR_MIN = 8'h60;
    localparam logic [7:0] A_SCISSOR_MAX = 8'h64;
    localparam logic [7:0] A_CAPS        = 8'h68;
    localparam logic [7:0] A_LIMITS      = 8'h6C;
    localparam logic [7:0] A_DEPTH_WORDS = 8'h70;
    localparam logic [7:0] A_TEX2_BASE   = 8'h78;
    localparam logic [7:0] A_TEX2_SIZE   = 8'h7C;
    localparam logic [7:0] A_TEX_LOD     = 8'h80;
    localparam logic [7:0] A_COMBINE     = 8'h84;
    localparam logic [7:0]  VERSION = 8'd2;            // see RAST_CAPS at the top
    localparam logic [23:0] CAPS    = 24'h007FFF;      // all fifteen: none of them can be left out of a build
    localparam int unsigned COUNTERS  = 6;

    // The last word of the depth, of the colours, of the texture
    // coordinates and of Q, the first of the texture coordinates, and the
    // word for the triangle LOD.
    localparam logic [6:0] LAST_XY  = 7'd5;    // the last word of the vertex positions, in a list of three vertices
    localparam logic [6:0] FIRST_Z  = 7'd19;
    localparam logic [6:0] LAST_Z   = 7'd24;
    localparam logic [6:0] LAST_RGB = 7'd42;
    localparam logic [6:0] LAST_Z_AT   = 7'd21;   // the same two in a list of three vertices
    localparam logic [6:0] FIRST_RGB   = 7'd25;
    localparam logic [6:0] LAST_RGB_AT = 7'd30;
    localparam logic [6:0] FIRST_UV = 7'd43;
    localparam logic [6:0] LAST_UV  = 7'd54;
    localparam logic [6:0] LAST_Q   = 7'd60;
    localparam logic [6:0] LOD      = 7'd61;
    localparam logic [6:0] FIRST_UV2 = 7'd62;     // the second texture's
    localparam logic [6:0] LAST_UV2  = 7'd73;
    localparam logic [15:0] LOWEST_LOD = 16'h8000;   // level 0 whatever Q is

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

    // The scissor rectangle as written, and what of it is on the surface:
    // like the turns, worked out a clock after a write and steady long
    // before a triangle's first row.
    logic [10:0] sc_x0, sc_y0, sc_x1, sc_y1;

    always_ff @(posedge clk) begin
        clip_x0 <= sc_x0;
        clip_y0 <= sc_y0;
        clip_x1 <= (sc_x1 < dst_w) ? sc_x1 : dst_w;
        clip_y1 <= (sc_y1 < dst_h) ? sc_y1 : dst_h;
    end

    logic       setup_on;    // mode bit 11, triangle setup: the list has the three vertices
    logic       alpha_on;    // mode bit 12, vertex alpha
    logic       color_on;    // mode bit 14, colour in perspective: counts for indexed triangles,
    wire        color_persp = shade && persp && color_on;     //   with shading and perspective
    logic       indexed;     // the triangle in setup is an indexed one: back-face culling is for these

    logic [6:0] count;   // the place in the list of the next parameter word
    wire  [6:0] last = texture    ? (two_tex ? LAST_UV2 : (mip && !setup_on) ? LOD : persp ? LAST_Q : LAST_UV)
                     : setup_on ? (shade ? LAST_RGB_AT : LAST_Z_AT)
                     :            (shade ? LAST_RGB : LAST_Z);

    // A parameter word is not written into the list straight from the bus:
    // "is this write taken?" comes late in the clock (it depends on who is
    // busy), and from it to the right 16 of 1,280 flip-flops is a long way.
    // So the word, its place and "write it" wait in registers for a clock,
    // and the drawing starts a clock later too, when the last word is in.
    logic        param_we;
    logic [6:0]  param_at;
    logic [15:0] param_word;
    logic        start_next;   // the list is complete and the engine free: `start` in the next clock

    // A list of three vertices: the last word starts the triangle setup, not
    // the drawing. Edge setup comes first. It reads the vertex positions from
    // places 0 to 5 (it keeps them: its own words go to the same places) and
    // the height, and writes words 0 to 18 by the way a word from the bus
    // takes, through the registers above.
    //
    // Its `done` starts attribute setup, which reads its per-vertex words
    // from the list and writes its six words an attribute by the same way.
    // (It divides by the triangle's area, by multiplying with the area's
    // reciprocal: edge setup says when it knows the area, about 140 clocks
    // before its `done`, and the reciprocal is made in that time.) Its own
    // `done` comes after its last word, so that word is in the list when
    // `start` follows, three clocks later at the earliest.
    //
    // All that goes on while the triangle before is drawn: the engine takes
    // what it needs of the list with `start`. `waiting` says that the list
    // has a triangle that is ready; it is given to the engine once that and everything
    // behind it is empty (`drawing` is off).
    logic        waiting;      // from a list's completion until the clock before `start`
    logic        edge_go;      // the last word of a list of three vertices has been taken
    logic        setting_up;   // from that clock to the last setup's `done`: one flip-flop for the bus,
                               //   which is in the way of every write (the setup's own `busy`
                               //   is a comparison of its state: 80.7 MHz in the worst of eight
                               //   placements when `busy` was made from that)
    /* verilator lint_off UNUSEDSIGNAL */
    logic        edge_busy;
    /* verilator lint_on UNUSEDSIGNAL */
    logic        edge_wr, edge_done, edge_reject;
    logic        edge_cull, edge_cull_left;   // back-face culling for the triangle in setup (below)
    logic        edge_area_known;   // the area is there: attribute setup begins its reciprocal, long before its `go`
    logic [4:0]  edge_at;
    logic [15:0] edge_word;

    // What edge setup hands to attribute setup.
    logic [95:0]        edge_verts;
    logic [31:0]        edge_area;
    logic               edge_left;
    logic [10:0]        edge_top;
    logic signed [15:0] edge_x;
    logic signed [16:0] edge_step;

    rast_edge_setup u_edge_setup (
        .clk,
        .rst,
        .go     (edge_go),
        .verts(params[16*6-1:0]),
        .height (dst_h),
        .cull     (edge_cull),
        .cull_left(edge_cull_left),
        .busy   (edge_busy),
        .wr     (edge_wr),
        .wr_at  (edge_at),
        .wr_data(edge_word),
        .done   (edge_done),
        .area_known(edge_area_known),
        .reject   (edge_reject),
        .verts_q     (edge_verts),
        .area     (edge_area),
        .left     (edge_left),
        .top_row  (edge_top),
        .long_x   (edge_x),
        .long_step(edge_step)
    );

    logic        attr_go;    // edge setup is done and there is something to draw
    /* verilator lint_off UNUSEDSIGNAL */
    logic        attr_busy;
    /* verilator lint_on UNUSEDSIGNAL */
    logic        attr_wr, attr_done;
    logic        setup_color;    // the triangle in setup has its colour in perspective
    logic [6:0]  attr_rd_at, attr_at;
    logic [15:0] attr_word;

    // Attribute setup reads a copy of the list of its own: a small memory in
    // LUTs, written with every word that the list is. The list's flip-flops
    // stand where the rasteriser's units need them, all over the chip, and
    // one word picked out of the list there was the design's slowest path in
    // one placement of eight. A word is in the copy in the same clock as in
    // the list, and is read in the clock of its address, as it was.
    // (The list has 80 places and a place's number 7 bits. In LUTs because the
    // attribute says so: left to itself, Yosys takes a block RAM for 128.)
    (* ram_style = "distributed" *)
    logic [15:0] attr_copy [128];

    always_ff @(posedge clk) if (param_we) attr_copy[param_at] <= param_word;

    // What of the mode it goes by, in flip-flops of its own: the mode's are where the
    // rest of the rasteriser needs them, and from there these bits were the slowest
    // path of three placements in eight. A clock late is early enough: the mode is written before the
    // triangle is, and edge setup comes first. (`keep`: or synthesis makes one flip-flop of these and others' copies.)
    (* keep *) logic setup_shade, setup_alpha, setup_texture, setup_persp, setup_two;

    always_ff @(posedge clk) begin
        setup_shade   <= shade;
        setup_alpha   <= alpha_on;
        setup_texture <= texture;
        setup_persp   <= persp;
        setup_two     <= two_tex;
    end

    rast_attr_setup u_attr_setup (
        .clk,
        .rst,
        .area_known(edge_area_known),
        .go       (attr_go),
        .shade    (setup_shade),
        .with_alpha(setup_alpha),
        .persp_color(setup_color),
        .texture  (setup_texture),
        .persp    (setup_persp),
        .two      (setup_two),
        .verts  (edge_verts),
        .area     (edge_area),
        .left     (edge_left),
        .top_row  (edge_top),
        .long_x   (edge_x),
        .long_step(edge_step),
        .rd_at    (attr_rd_at),
        .rd_data  (attr_copy[attr_rd_at]),
        .wr       (attr_wr),
        .wr_at    (attr_at),
        .wr_data  (attr_word),
        .busy     (attr_busy),
        .done     (attr_done)
    );

    // ---- the triangle LOD ------------------------------------------------------------------
    // Made beside edge setup, of the same vertices, and done long before
    // attribute setup is. A triangle that is not drawn after all stops it:
    // the next one may bring its own word 61 (without triangle setup).
    logic        lod_busy, lod_wr;
    logic [15:0] lod_word;

    rast_triangle_lod u_triangle_lod (
        .clk,
        .rst,
        .list_we  (param_we),
        .list_at  (param_at),
        .list_word(param_word),
        .go       (edge_go && texture && mip),
        .stop     (edge_done && edge_reject),
        .persp,
        .nearest  (!trilin),
        .bias     (lod_fixed ? 12'sd0 : tex_lod),
        .verts    (edge_verts),
        .area     (edge_area),
        .busy     (lod_busy),
        .wr       (lod_wr),
        .word     (lod_word)
    );

    // The second texture's, in a unit of its own: one after the other in one unit
    // would take longer than the rest of the setup.
    logic        lod2_busy, lod2_wr;
    logic [15:0] lod2_word;

    rast_triangle_lod #(.ST_AT(FIRST_UV2)) u_second_lod (
        .clk,
        .rst,
        .list_we  (param_we),
        .list_at  (param_at),
        .list_word(param_word),
        .go       (edge_go && texture && mip && two_tex && tex2_levels),
        .stop     (edge_done && edge_reject),
        .persp,
        .nearest  (!tex2_trilin),
        .bias     (lod2_fixed ? 12'sd0 : tex2_lod),
        .verts    (edge_verts),
        .area     (edge_area),
        .busy     (lod2_busy),
        .wr       (lod2_wr),
        .word     (lod2_word)
    );

    // Of a list of edge parameters and gradients there is no triangle LOD for
    // the second texture, and no alpha at the vertices. (An indexed triangle
    // is never such a list, whatever mode bit 11 says.)
    wire no_setup = !setup_on && !indexed;

    // What the engine is told beside the list changes with `start` (in the
    // clock before it, `indexed` is still this triangle's: a write that begins
    // the next one is taken in that clock at the earliest). Until then the second
    // texture's triangle LOD waits here; the first one's is in the list.
    logic [15:0] lod2_made;

    always_ff @(posedge clk) begin
        if (lod2_wr) lod2_made <= lod2_word;
        if (start_next) begin
            second_lod  <= no_setup ? LOWEST_LOD : lod2_made;
            vtx_alpha   <= shade && alpha_on && !no_setup;
            persp_color <= color_persp && indexed;
        end
        // (Steady long before attribute setup begins: the mode and `indexed` change only by a write.)
        setup_color <= color_persp && indexed;
    end

    logic was_waiting;
    always_ff @(posedge clk) was_waiting <= waiting && !rst;

    always_ff @(posedge clk) if (!rst) begin
        assert (!((attr_done || waiting) && (lod_busy || lod_wr || lod2_busy || lod2_wr)))
            else $error("the drawing starts without its triangle LOD");
        // (Its own last word may come with the first clock of `waiting`, and the next one's first with `start`.)
        assert (!(was_waiting && param_we))
            else $error("a word for the list of a triangle that is ready");
        assert (!(lod_wr && param_we && param_at == LOD))
            else $error("two words for the triangle LOD's place in one clock");
    end

    // ---- the vertex buffer, and indexed triangles ----------------------------------------
    // The vertex buffer is written through a register, like the list: a
    // word is there two clocks after its write, which is before anything
    // reads it (primitive assembly reads its first word four clocks after
    // the write that starts it, and writes wait while it works).
    logic [IW-1:0] vtx_index;   // the vertex that the next word written belongs to
    logic [3:0]    vtx_word;    //   and the word within it
    wire  [3:0]    vtx_last = texture ? (two_tex ? 4'd14 : persp ? 4'd10 : 4'd8)
                                     : color_persp ? 4'd10 : shade ? 4'd4 : 4'd2;
    logic          vtx_we;
    logic [IW+3:0] vtx_waddr;
    logic [15:0]   vtx_wdata;

    logic [IW+3:0] vtx_raddr;
    logic [15:0]   vtx_rdata;

    ram_dual_clock #(.WIDTH(16), .DEPTH(1 << (IW + 4))) u_vtx_ram (
        .wr_clk (clk),
        .wr_en  (vtx_we),
        .wr_addr(vtx_waddr),
        .wr_data(vtx_wdata),
        .rd_clk (clk),
        .rd_addr(vtx_raddr),
        .rd_data(vtx_rdata)
    );

    logic [1:0]      topology;      // RAST_PRIM [1:0]: list, strip, fan
    logic [1:0]      cull;          // RAST_PRIM [3:2]: back-face culling, and which winding
    logic [1:0]      idx_seen;      // indices there are for the next triangle: 0, 1 or 2
    logic [IW-1:0]   idx_first;     // those two
    logic [IW-1:0]   idx_prev;
    logic            strip_odd;     // a strip's every second triangle
    logic [3*IW-1:0] tri_indices;   // the triangle that is being made: its indices, the first that came lowest
    logic            tri_odd;       //   and whether it is a strip's every second one

    // For timing, three things wait in registers of their own here:
    //  - A word written to RAST_INDEX: what it starts is worked out in the
    //    clock after the write (the bus comes from far away and late), and
    //    `setting_up` keeps other writes away for that clock.
    //  - The mode that a triangle's list is made in: a copy taken when the
    //    triangle starts, which it is safe to take, since the mode cannot
    //    change while busy. (The mode's own bits go to the engine as well,
    //    which is not near.)
    //  - The made list's words on their way to the list: they come straight
    //    out of the vertex buffer, which is slow to give them.
    logic            index_we;
    /* verilator lint_off UNUSEDSIGNAL */
    logic [15:0]     index_word;    // (bits 8 to 14 are not looked at)
    /* verilator lint_on UNUSEDSIGNAL */
    logic            asm_shade, asm_texture, asm_persp, asm_two, asm_alpha, asm_color;

    logic        asm_go, asm_wr, asm_done, asm_swapped;
    logic [6:0]  asm_at;
    logic [15:0] asm_word;
    logic        asm_wr_q, asm_done_q;
    logic [6:0]  asm_at_q;
    logic [15:0] asm_word_q;

    rast_prim_assembly #(.IW(IW)) u_assembly (
        .clk,
        .rst,
        .go      (asm_go),
        .indices (tri_indices),
        .shade   (asm_shade),
        .with_alpha (asm_alpha),
        .persp_color(asm_color),
        .texture (asm_texture),
        .persp   (asm_persp),
        .two     (asm_two),
        .rd_at   (vtx_raddr),
        .rd_data (vtx_rdata),
        .wr      (asm_wr),
        .wr_at   (asm_at),
        .wr_data (asm_word),
        .done    (asm_done),
        .swapped (asm_swapped)
    );

    always_ff @(posedge clk) if (!rst) begin
        assert (2'(edge_wr) + 2'(attr_wr) + 2'(asm_wr_q) <= 2'd1)
            else $error("two words for the list in one clock");
    end

    // Culled (above, at edge setup's `cull`): the triangle's winding, in
    // index order, is the one that RAST_PRIM does not want. Edge setup has
    // the winding of the sorted three (`left`: not clockwise); the sort and
    // the strip each may have turned it over. Edge setup ends such a
    // triangle as soon as it knows `left`, with `reject`.
    assign edge_cull      = indexed && cull[0];
    assign edge_cull_left = cull[1] ^ asm_swapped ^ tri_odd;

    // `start`, `clear` and `tex_flush` are registers, so the rest sees them
    // one clock after the write; `drawing` and `busy` cover those clocks too. `working` is assembled
    // from all over the rasteriser (the depth buffer's part of it sits among
    // 75 block RAMs), so it goes through a flip-flop here before it is used,
    // or two: one for the engine's next triangle, one for the bus and the rest of the system.
    logic drawing_q, busy_q;
    wire  begun   = start_next || start || clear || tex_flush;
    wire  drawing = drawing_q || begun;               // the engine, the pixels' way to the memory, a clear, a flush
    wire  in_setup = setting_up || waiting;           // the list and all that writes it

    always_ff @(posedge clk) begin
        drawing_q <= !rst && (working || begun);
        busy_q    <= !rst && (working || begun || in_setup);
    end

    assign busy = busy_q || begun || in_setup;

    // What a write waits for: see the top. `reading`: the vertex buffer is
    // read for a triangle, or may be (an index has come that is not yet looked at).
    logic reading;
    logic held_back;

    always_comb begin
        unique case (bus_kind)
            2'd1:    held_back = in_setup;
            2'd2:    held_back = reading;
            default: held_back = busy;
        endcase
    end

    logic [1:0] kind_of_addr;
    rast_write_kind u_kind (.addr(bus_addr), .kind(kind_of_addr));

    always_ff @(posedge clk) if (!rst && bus_valid && bus_write) begin
        assert (bus_kind == kind_of_addr)
            else $error("a write whose kind is not its address's");
    end

    assign bus_ready = !(bus_write && held_back);

    // RAST_INDEX's word with bit 15 (primitive restart): the indices before
    // it do not count.
    wire [1:0] idx_seen_now = index_word[15] ? 2'd0 : idx_seen;
    wire       strip_odd_now  = !index_word[15] && strip_odd;

    // The counters. What they count comes from all over the rasteriser,
    // so each event waits in a flip-flop here first: counting is then a
    // clock late, which nobody notices (a read after the drawing has ended
    // finds `busy` still set for that clock).
    logic [COUNTERS-1:0]       event_q;
    logic [COUNTERS-1:0][31:0] counter;
    logic                      zero;       // one clock: all counters to 0

    always_ff @(posedge clk) begin
        event_q <= {cache_busy, busy_q, fetched, pixel_out, pixel_in, start};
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
        edge_go   <= 1'b0;
        attr_go  <= 1'b0;
        asm_go  <= 1'b0;
        vtx_we    <= 1'b0;
        index_we    <= 1'b0;
        asm_wr_q   <= asm_wr && !rst;
        asm_at_q   <= asm_at;
        asm_word_q <= asm_word;
        asm_done_q <= asm_done && !rst;
        if (param_we) params[16*param_at +: 16] <= param_word;
        if (lod_wr)   params[16*LOD +: 16]      <= lod_word;    // (not by the list's way: edge setup writes meanwhile)
        // A word on its way into the list: from one of the three that make
        // words here, or else from the bus (never both: `busy` keeps the
        // bus's away; and never two of the three: one runs after the
        // other). What the word is and where it goes are taken in every
        // clock, word or no word: so they do not wait for the bus's write
        // to be decoded, which comes late, and `param_we` alone does.
        // The same holds for a vertex's word and for RAST_INDEX's.
        param_at   <= edge_wr ? 7'(edge_at) : attr_wr ? attr_at : asm_wr_q ? asm_at_q : count;
        param_word <= edge_wr ? edge_word : attr_wr ? attr_word : asm_wr_q ? asm_word_q : bus_wdata[15:0];
        vtx_waddr    <= {vtx_index, vtx_word};
        vtx_wdata  <= bus_wdata[15:0];
        if (!index_we) index_word <= bus_wdata[15:0];     // (in the clock after its write it is looked at, below)
        if (edge_wr || attr_wr || asm_wr_q) param_we <= 1'b1;
        // The list of an indexed triangle is made: on to edge setup.
        if (asm_done_q && !rst) {edge_go, reading} <= 2'b10;
        // A word written to RAST_INDEX, in the clock after its write: an
        // index. The third of a triangle starts primitive assembly.
        if (index_we && !rst) begin
            {setting_up, reading} <= 2'b00;         // unless a triangle starts, below
            if (idx_seen_now != 2'd2) begin
                if (idx_seen_now == 2'd0) idx_first  <= index_word[IW-1:0];
                else                  idx_prev <= index_word[IW-1:0];
                idx_seen <= idx_seen_now + 2'd1;
                strip_odd  <= strip_odd_now;
            end else begin                          // the third: a triangle
                count      <= '0;
                indexed <= 1'b1;
                {asm_shade, asm_texture, asm_persp, asm_two, asm_alpha, asm_color} <= {shade, texture, persp, two_tex, alpha_on, color_on};
                {asm_go, setting_up, reading} <= 3'b111;
                tri_indices     <= {index_word[IW-1:0], idx_prev, idx_first};
                tri_odd <= strip_odd_now;
                unique case (topology)
                    2'd1: begin                         // a strip: the last two go on, turned over
                        idx_first  <= idx_prev;
                        idx_prev <= index_word[IW-1:0];
                        strip_odd       <= !strip_odd_now;
                    end
                    2'd2: idx_prev <= index_word[IW-1:0];       // a fan: the first and the last go on
                    default: idx_seen <= 2'd0;                      // a list: none does
                endcase
            end
        end
        // Edge setup is done: rejected or culled, or on to attribute setup.
        // Attribute setup is done: the triangle is ready, and is drawn when the one before it has been.
        if (edge_done && !rst) begin
            if (edge_reject) setting_up <= 1'b0;
            else             attr_go    <= 1'b1;
        end
        if (attr_done && !rst) begin
            setting_up <= 1'b0;
            waiting    <= 1'b1;
        end
        if (waiting && !drawing && !rst) begin
            waiting    <= 1'b0;
            start_next <= 1'b1;
        end
        if (rst) begin
            count       <= '0;
            setup_on    <= 1'b0;
            alpha_on    <= 1'b0;
            color_on    <= 1'b0;
            two_tex      <= 1'b0;
            setting_up  <= 1'b0;
            waiting     <= 1'b0;
            reading     <= 1'b0;
            indexed  <= 1'b0;
            index_we     <= 1'b0;
            vtx_index   <= '0;
            vtx_word <= '0;
            topology        <= '0;
            cull        <= '0;
            idx_seen        <= '0;
            strip_odd         <= 1'b0;
            dst_base    <= '0;
            dst_w       <= 11'(WIDTH);
            dst_h       <= 11'(HEIGHT);
            depth_test  <= 1'b1;
            depth_write <= 1'b1;
            depth_func  <= 3'd1;        // less: nearer wins
            depth_only  <= 1'b0;
            depth_clear <= 16'hFFFF;    // the farthest
            shade       <= 1'b0;
            dither      <= 1'b0;
            texture     <= 1'b0;
            filter      <= 1'b0;
            persp       <= 1'b0;
            mip         <= 1'b0;
            morton      <= 1'b0;
            fog         <= 1'b0;
            trilin      <= 1'b0;
            {lod_fixed, tex_lod} <= '0;
            {lod2_fixed, tex2_lod} <= '0;
            {tex2_trilin, tex2_levels} <= '0;
            fog_color   <= '0;
            blend       <= 1'b0;
            blend_mode  <= '0;
            alpha       <= 8'hFF;
            alpha_func  <= 3'd7;        // always: every pixel passes
            alpha_ref   <= '0;
            color       <= '0;
            tex_base    <= '0;
            tex_nu      <= '0;
            tex_nv      <= '0;
            tex_levels  <= 1'b0;
            tex_format  <= '0;
            tex_clamp   <= '0;
            tex2_base    <= '0;
            tex2_nu      <= '0;
            tex2_nv      <= '0;
            tex2_format  <= '0;
            tex2_clamp   <= '0;
            tex2_filter  <= 1'b0;
            tex2_combine <= '0;
            {no_vtx_alpha, no_tex_alpha, color_combine} <= '0;
            {sc_y0, sc_x0} <= '0;
            {sc_y1, sc_x1} <= {11'd1024, 11'd1024};
        end else if (bus_valid && bus_write && !held_back) begin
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
                A_MODE: begin
                    {setup_on, trilin, fog, morton, mip, persp, filter, texture, dither, shade, depth_write, depth_test}
                           <= bus_wdata[11:0];
                    {color_on, two_tex, alpha_on} <= bus_wdata[14:12];
                end
                A_DEPTH: {depth_only, depth_func, depth_clear} <= bus_wdata[19:0];
                A_BLEND: {blend_mode, blend, alpha} <= bus_wdata[10:0];
                A_ALPHA_TEST: {alpha_func, alpha_ref} <= bus_wdata[10:0];
                A_SCISSOR_MIN: {sc_y0, sc_x0} <= {bus_wdata[26:16], bus_wdata[10:0]};
                A_SCISSOR_MAX: {sc_y1, sc_x1} <= {bus_wdata[26:16], bus_wdata[10:0]};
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
                    tex_format <= bus_wdata[10:9];
                    tex_clamp  <= bus_wdata[12:11];
                end
                A_TEX_LOD: {lod2_fixed, tex2_lod, lod_fixed, tex_lod} <= {bus_wdata[28:16], bus_wdata[12:0]};
                A_COMBINE: {no_vtx_alpha, no_tex_alpha, color_combine} <= {bus_wdata[5:4], bus_wdata[2:0]};
                A_TEX2_BASE: tex2_base <= {bus_wdata[AW-1:BLOCK], BLOCK'(0)};
                A_TEX2_SIZE: begin
                    tex2_nu     <= side(bus_wdata[3:0]);
                    tex2_nv     <= side(bus_wdata[7:4]);
                    {tex2_combine, tex2_filter, tex2_clamp, tex2_format, tex2_levels} <= bus_wdata[16:8];
                    tex2_trilin <= bus_wdata[17];
                end
                A_PARAM: begin
                    param_we   <= 1'b1;
                    if (count >= last) begin
                        count      <= '0;
                        indexed <= 1'b0;
                        if (setup_on) {edge_go, setting_up} <= 2'b11;
                        else          waiting <= 1'b1;
                    end else if (count == LAST_XY && setup_on) begin
                        count <= FIRST_Z;
                    end else if (count == LAST_Z_AT && setup_on) begin
                        count <= shade ? FIRST_RGB : FIRST_UV;
                    end else if (count == LAST_RGB_AT && setup_on) begin
                        count <= FIRST_UV;
                    end else if (count == LAST_Z && !shade) begin
                        count <= FIRST_UV;
                    end else if ((count == LAST_UV && !persp) || count == LAST_Q) begin
                        count <= (mip && !setup_on) ? LOD : FIRST_UV2;
                    end else begin
                        count <= count + 7'd1;
                    end
                end
                A_VTX_ADDR: begin
                    vtx_index   <= bus_wdata[IW-1:0];
                    vtx_word <= 4'd0;
                end
                A_VTX_DATA: begin
                    vtx_we   <= 1'b1;
                    if (vtx_word >= vtx_last) begin
                        vtx_index   <= vtx_index + IW'(1);
                        vtx_word <= 4'd0;
                    end else if (vtx_word == 4'd2 && !shade) begin
                        vtx_word <= 4'd5;
                    end else if (vtx_word == 4'd4 && !texture) begin       // (colour in perspective)
                        vtx_word <= 4'd9;
                    end else if (vtx_word == 4'd8 && !persp) begin
                        vtx_word <= 4'd11;
                    end else begin
                        vtx_word <= vtx_word + 4'd1;
                    end
                end
                A_PRIM: begin
                    {cull, topology} <= bus_wdata[3:0];
                    idx_seen         <= 2'd0;
                    strip_odd          <= 1'b0;
                end
                A_INDEX: begin                       // (looked at in the next clock, above)
                    index_we    <= 1'b1;
                    {setting_up, reading} <= 2'b11;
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
            A_MODE:     bus_rdata = {17'd0, color_on, two_tex, alpha_on, setup_on, trilin, fog, morton, mip, persp, filter, texture, dither, shade,
                                     depth_write, depth_test};
            A_DEPTH:    bus_rdata = {12'd0, depth_only, depth_func, depth_clear};
            A_BLEND:    bus_rdata = {21'd0, blend_mode, blend, alpha};
            A_ALPHA_TEST: bus_rdata = {21'd0, alpha_func, alpha_ref};
            A_SCISSOR_MIN: bus_rdata = {5'd0, sc_y0, 5'd0, sc_x0};
            A_SCISSOR_MAX: bus_rdata = {5'd0, sc_y1, 5'd0, sc_x1};
            A_CAPS:        bus_rdata = {VERSION, CAPS};
            A_LIMITS:      bus_rdata = {16'd0, 4'(BLOCK), 4'(IW), 4'(CACHE_SETS), 4'(TB)};
            A_DEPTH_WORDS: bus_rdata = 32'(DEPTH_WORDS);
            A_FOG_COLOR: bus_rdata = {16'd0, fog_color};
            A_PARAM:    bus_rdata = {25'd0, count};
            A_VTX_ADDR: bus_rdata = {20'd0, vtx_word, 8'(vtx_index)};
            A_PRIM:     bus_rdata = {28'd0, cull, topology};
            A_COLOR:    bus_rdata = {16'd0, color};
            A_TEX_BASE: bus_rdata = 32'(tex_base);
            A_TEX_SIZE: bus_rdata = {19'd0, tex_clamp, tex_format, tex_levels, tex_nv, tex_nu};
            A_TEX2_BASE: bus_rdata = 32'(tex2_base);
            A_TEX2_SIZE: bus_rdata = {14'd0, tex2_trilin, tex2_combine, tex2_filter, tex2_clamp, tex2_format, tex2_levels,
                                      tex2_nv, tex2_nu};
            A_COMBINE:  bus_rdata = {26'd0, no_vtx_alpha, no_tex_alpha, 1'b0, color_combine};
            A_TEX_LOD:  bus_rdata = {3'd0, lod2_fixed, tex2_lod, 3'd0, lod_fixed, tex_lod};
            A_FETCHES:  bus_rdata = fetches;
            default:    bus_rdata = '0;
        endcase
        for (int n = 0; n < COUNTERS; n++)
            if (bus_addr == A_COUNTERS + 8'(4 * n)) bus_rdata = counter[n];
    end
endmodule
