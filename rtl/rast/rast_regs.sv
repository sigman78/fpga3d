// Registers of the rasteriser, a target on the register bus.
//
//   +0x00 RAST_CTRL      write  [0] set the whole depth buffer to "far";
//                               [1] forget the texture words that are kept
//                               (rtl/rast/rast_cache.sv): after writing to
//                               where a texture is;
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
//   +0x10 RAST_PARAM     write  [15:0] the next parameter word of a triangle;
//                               the last one starts the drawing
//                        read   [5:0] how many words of the list are there
//   +0x14 RAST_COLOR     [15:0] the colour of triangles drawn without shading
//   +0x18 RAST_TEX_BASE  [23:6] memory word address of the texture that
//                               triangles are drawn with: a multiple of 64
//                               (bits 5:0 are not kept)
//   +0x1C RAST_TEX_SIZE  [3:0] n: it is 2**n x 2**n words (n above the largest
//                              there is, is taken as the largest)
//                        [4] and has its smaller copies ("MIP levels"), which
//                            follow it in the memory: 2**(n-1) x 2**(n-1)
//                            words, and so on down to one
//   +0x20 RAST_TEX_FETCHES read  how many blocks of 64 texture words have been
//                               fetched from the memory since the last
//                               "forget" (or reset)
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
    parameter int unsigned PARAMS = 62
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
    output logic                   busy,       // from the clock after the write that started it,
                                               //   until the clock after `working` has ended

    output logic                   start,      // one clock: draw the triangle in `params`
    output logic                   clear,      // one clock: clear the depth buffer
    output logic                   tex_flush,  // one clock: forget the texture words that are kept
    output logic [16*PARAMS-1:0]   params,     // word k is params[16*k +: 16]

    output logic [AW-1:0]          dst_base,
    output logic [10:0]            dst_w,
    output logic [10:0]            dst_h,
    output logic                   depth_test,
    output logic                   depth_write,
    output logic                   shade,
    output logic                   dither,
    output logic                   texture,
    output logic                   filter,
    output logic                   persp,
    output logic                   mip,
    output logic [15:0]            color,
    output logic [AW-1:0]          tex_base,
    output logic [3:0]             tex_n,      // the texture is 2**tex_n texels a side
    output logic                   tex_levels  // and its smaller copies follow it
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

    // The last word of the depth, of the colours, of the texture
    // coordinates and of Q, the first of the texture coordinates, and the
    // word for the MIP level.
    localparam logic [5:0] LAST_Z   = 6'd24;
    localparam logic [5:0] LAST_RGB = 6'd42;
    localparam logic [5:0] FIRST_UV = 6'd43;
    localparam logic [5:0] LAST_UV  = 6'd54;
    localparam logic [5:0] LAST_Q   = 6'd60;
    localparam logic [5:0] LOD      = 6'd61;

    // An 11-bit size field, stopped at 1024.
    function automatic logic [10:0] size(input logic [10:0] field);
        return field[10] ? 11'd1024 : field;
    endfunction

    logic [5:0] count;   // the place in the list of the next parameter word
    wire  [5:0] last = texture ? (mip ? LOD : persp ? LAST_Q : LAST_UV) : shade ? LAST_RGB : LAST_Z;

    // A parameter word is not written into the list straight from the bus:
    // "is this write taken?" comes late in the clock (it depends on who is
    // busy), and from it to the right 16 of 992 flip-flops is a long way.
    // So the word, its place and "write it" wait in registers for a clock,
    // and the drawing starts a clock later too, when the last word is in.
    logic        param_we;
    logic [5:0]  param_at;
    logic [15:0] param_word;
    logic        start_next;   // the last word has been taken: `start` in the next clock

    // `start`, `clear` and `tex_flush` are registers, so the rest sees them
    // one clock after the write (`start` two); `busy` covers those clocks too. `working` is gathered
    // from all over the rasteriser (the depth buffer's part of it sits among
    // 75 block RAMs), so it goes through a flip-flop of its own here before
    // it travels on to the bus and to the rest of the system.
    logic working_q;

    assign busy      = working_q || start_next || start || clear || tex_flush;
    assign bus_ready = !(bus_write && busy);

    always_ff @(posedge clk) working_q <= !rst && (working || start_next || start || clear || tex_flush);

    always_ff @(posedge clk) begin
        start_next <= 1'b0;
        start      <= start_next && !rst;
        clear      <= 1'b0;
        tex_flush  <= 1'b0;
        param_we   <= 1'b0;
        if (param_we) params[16*param_at +: 16] <= param_word;
        if (rst) begin
            count       <= '0;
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
            color       <= '0;
            tex_base    <= '0;
            tex_n       <= '0;
            tex_levels  <= 1'b0;
        end else if (bus_valid && bus_write && !busy) begin
            unique case (bus_addr)
                A_CTRL: begin
                    clear     <= bus_wdata[0];
                    tex_flush <= bus_wdata[1];
                    count     <= '0;
                end
                A_DST_BASE: dst_base <= bus_wdata[AW-1:0];
                A_DST_SIZE: begin
                    dst_w <= size(bus_wdata[10:0]);
                    dst_h <= size(bus_wdata[26:16]);
                end
                A_MODE:  {mip, persp, filter, texture, dither, shade, depth_write, depth_test} <= bus_wdata[7:0];
                A_COLOR: color <= bus_wdata[15:0];
                A_TEX_BASE: tex_base <= {bus_wdata[AW-1:BLOCK], BLOCK'(0)};
                A_TEX_SIZE: begin
                    tex_n      <= (bus_wdata[3:0] > 4'(TB)) ? 4'(TB) : bus_wdata[3:0];
                    tex_levels <= bus_wdata[4];
                end
                A_PARAM: begin
                    param_we   <= 1'b1;
                    param_at   <= count;
                    param_word <= bus_wdata[15:0];
                    if (count >= last) begin
                        count      <= '0;
                        start_next <= 1'b1;
                    end else if (count == LAST_Z && !shade) begin
                        count <= FIRST_UV;
                    end else if (count == LAST_UV && !persp) begin
                        count <= LOD;
                    end else begin
                        count <= count + 6'd1;
                    end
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
            A_MODE:     bus_rdata = {24'd0, mip, persp, filter, texture, dither, shade, depth_write, depth_test};
            A_PARAM:    bus_rdata = {26'd0, count};
            A_COLOR:    bus_rdata = {16'd0, color};
            A_TEX_BASE: bus_rdata = 32'(tex_base);
            A_TEX_SIZE: bus_rdata = {27'd0, tex_levels, tex_n};
            A_FETCHES:  bus_rdata = fetches;
            default:    bus_rdata = '0;
        endcase
    end
endmodule
