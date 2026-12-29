// The rasteriser: draws triangles with a depth buffer, on parameters written
// to its registers: in one colour or with the colour changing evenly from
// vertex to vertex, and with a texture if wanted, which can be drawn in
// perspective, and from its mip levels where it is small on the screen. The
// PC works the parameters out (sw/host/raster.py).
//
//   register bus --> rast_regs --> rast_engine --> rast_blend --> pipe_reg --> memory
//                                    |  ^   | ^         ^             ^         |
//                                    v  |   v |         |             | reads   | answers
//                             rast_depth    rast_cache -|-------------+---------+
//                             (depth buffer)            +-------------------------+
//
// The depth buffer is block RAM. Textures are in the memory, and the engine
// asks rast_cache for the words it needs: that keeps 2**CACHE_SETS blocks
// of 64 words in block RAM and reads a block from the memory when a pixel
// needs one that it does not have. rast_blend takes the finished pixels to
// the memory, and blends them with what is there if that is wanted, for
// which it reads as well. Inside the engine, rast_edge follows a
// triangle's edges, a rast_attr interpolates each attribute across it,
// rast_persp (with rast_recip) divides for the texture coordinates and
// chooses among the mip levels, and rast_queue is where pixels wait when the
// cache has to fetch.
//
// The registers and the parameter list are in rtl/rast/rast_regs.sv, how a
// triangle becomes pixels is described in rtl/rast/rast_engine.sv, and what
// exactly is drawn is defined by the model in sim/models/raster_model.py.
//
// As in the 2D accelerator, the pipeline register gives the memory side
// outputs that come straight from flip-flops, and `busy` stays high until
// the last write has left it.
module rasteriser #(
    parameter int unsigned WIDTH       = 320,   // of the surface after reset
    parameter int unsigned HEIGHT      = 240,
    parameter int unsigned AW          = 24,
    parameter int unsigned DEPTH_WORDS = 320 * 240,
    parameter int unsigned TEX_BITS    = 8,     // the largest texture is 2**TEX_BITS texels a side
    parameter int unsigned CACHE_SETS  = 10,    // the texture cache keeps 2**CACHE_SETS blocks of 64 words
    parameter int unsigned BLEND_FIFO  = 64     // blended pixels are read from the memory, and then written, in
                                                //   batches of up to this many less 8: a power of two, at least 16.
                                                //   (512 was measured: 18 % faster for large blended triangles,
                                                //   and the FIFOs are then block RAM, which cost timing margin:
                                                //   docs/hist/2026-12-20-alpha-blend-back.md)
) (
    input  logic          clk,
    input  logic          rst,        // synchronous, active high

    input  logic          bus_valid,  // already qualified with this target's address range
    input  logic          bus_write,
    input  logic [7:0]    bus_addr,
    input  logic [1:0]    bus_kind,   // with the address: what a write to it waits for (rtl/rast/rast_write_kind.sv)
    input  logic [31:0]   bus_wdata,
    output logic          bus_ready,
    output logic [31:0]   bus_rdata,

    output logic          busy,

    output logic          req_valid,  // memory accesses: pixels written, textures read
    input  logic          req_ready,
    output logic          req_write,
    output logic [AW-1:0] req_addr,
    output logic [15:0]   req_wdata,
    input  logic          rsp_valid,  // what was read
    input  logic [15:0]   rsp_rdata
);
    localparam int unsigned PARAMS = 80;
    localparam int unsigned TB     = TEX_BITS;
    localparam int unsigned BLOCK  = 6;
    localparam int unsigned BANKS  = (DEPTH_WORDS + 1023) / 1024;
    localparam int unsigned DAW    = ((BANKS > 1) ? $clog2(BANKS) : 1) + 10;

    logic                 start, clear, clearing, working, tex_flush, cache_busy;
    logic                 pixel_in, pixel_out, fetched;   // for the counters
    logic [16*PARAMS-1:0] params;
    logic [AW-1:0]        dst_base;
    logic [10:0]          dst_w;
    logic [10:0]          clip_x0, clip_x1, clip_y0, clip_y1;
    logic [3:0]           dst_turns;
    logic                 depth_test, depth_write, shade, dither, texture, filter, persp, mip, morton, fog;
    logic                 trilin;
    logic                 lod_fixed;
    logic signed [11:0]   tex_lod;
    logic                 lod2_fixed;
    logic signed [11:0]   tex2_lod;
    logic [15:0]          second_lod;
    logic                 vtx_alpha, persp_color;
    logic [2:0]           color_combine;
    logic                 no_tex_alpha, no_vtx_alpha;
    logic [2:0]           depth_func;
    logic                 blend;
    logic [1:0]           blend_mode;
    logic [7:0]           alpha;
    logic [2:0]           alpha_func;
    logic [7:0]           alpha_ref;
    logic [1:0]           tex_format;
    logic [1:0]           tex_clamp;
    logic                 depth_only;
    logic [15:0]          depth_clear;
    logic [15:0]          fog_color;
    logic                 fog_we;
    logic [5:0]           fog_at;
    logic [7:0]           fog_value;
    logic [15:0]          color;
    logic [AW-1:0]        tex_base;
    logic [3:0]           tex_nu, tex_nv;
    logic                 tex_levels;
    logic                 two_tex;                  // the second texture
    logic [AW-1:0]        tex2_base;
    logic [3:0]           tex2_nu, tex2_nv;
    logic [1:0]           tex2_format, tex2_clamp;
    logic [2:0]           tex2_combine;
    logic                 tex2_filter, tex2_levels, tex2_trilin;
    logic [31:0]          fetches;

    logic                      lk_valid, lk_hit, lk_miss;
    logic [3:0]                lk_need;
    logic [3:0][AW-BLOCK-1:0]  lk_block;
    logic [3:0]                lk_top;
    logic [3:0][BLOCK-3:0]     lk_word;
    logic [3:0][15:0]          lk_data;

    logic                 fetch_valid, fetch_ready;
    logic [AW-1:0]        fetch_addr;

    logic [DAW-1:0]       depth_raddr, depth_waddr;
    logic [15:0]          depth_rdata, depth_wdata;
    logic                 depth_wr;

    logic                 eng_valid, eng_ready;     // pixels from the engine,
    logic [AW-1:0]        eng_addr;
    logic [23:0]          eng_color;
    logic [7:0]           eng_alpha;
    logic [2:0]           eng_dither;
    logic                 px_valid, px_ready;       //   and a register later, for rast_blend
    logic [AW-1:0]        px_addr;
    logic [23:0]          px_color;
    logic [7:0]           px_alpha;
    logic [2:0]           px_dither;

    logic                 out_valid, out_write;     // rast_blend's reads and writes,
    logic                 out_ready_read, out_ready_write;     //   and whether they are taken: each its own
    logic [AW-1:0]        out_addr;
    logic [15:0]          out_wdata;
    logic                 blend_reading, blend_busy;

    rast_regs #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .AW(AW), .TB(TB), .BLOCK(BLOCK), .PARAMS(PARAMS),
                .DEPTH_WORDS(DEPTH_WORDS), .CACHE_SETS(CACHE_SETS)) u_regs (
        .working(working || clearing || cache_busy || px_valid || blend_busy || req_valid),
        .*
    );

    // The engine gets the mode's bit for perspective a clock late, from a
    // flip-flop of its own. The bit has users at both ends of the
    // rasteriser (the register block's triangle setup and its vertex buffer;
    // the engine's division, which has ten levels of logic after it), and one
    // flip-flop cannot be near both. A clock late is safe: the mode is
    // written while nothing is drawn, and the engine starts two clocks
    // after the write that starts it, at the earliest.
    logic persp_e;

    always_ff @(posedge clk) persp_e <= persp;

    // And the fog's bit, with the one case in which it does not count: a
    // pixel blended as premultiplied alpha is not put in fog (the fog's
    // colour would be added where the pixel is transparent).
    logic fog_e;

    always_ff @(posedge clk) fog_e <= fog && !(blend && blend_mode == 2'd3);

    rast_engine #(.AW(AW), .DEPTH_WORDS(DEPTH_WORDS), .DAW(DAW), .TB(TB), .BLOCK(BLOCK), .SETS(CACHE_SETS),
                  .PARAMS(PARAMS)) u_engine (
        .persp(persp_e),
        .fog(fog_e),
        .req_valid(eng_valid),
        .req_ready(eng_ready),
        .req_addr  (eng_addr),
        .req_color (eng_color),
        .req_alpha (eng_alpha),
        .req_dither(eng_dither),
        .*
    );

    // Between the engine's FIFO and rast_blend, a register in both
    // directions. The FIFO is a block RAM, whose word comes late in the
    // clock, and for a blended pixel rast_blend sends that word's address
    // on to the memory as a read in the same clock; and whether a pixel is
    // taken goes back the other way, from the cache's state and the memory's
    // `ready` to the FIFO's read address. Each was a path across the whole
    // rasteriser. (A pixel in here is counted by neither side: `px_valid`
    // is part of `working`.)
    pipe_reg #(.WIDTH(AW + 24 + 8 + 3), .REGISTER_READY(1'b1)) u_pixels (
        .clk      (clk),
        .rst      (rst),
        .in_data  ({eng_addr, eng_color, eng_alpha, eng_dither}),
        .in_valid (eng_valid),
        .in_ready (eng_ready),
        .out_data ({px_addr, px_color, px_alpha, px_dither}),
        .out_valid(px_valid),
        .out_ready(px_ready)
    );

    rast_blend #(.AW(AW), .DEPTH(BLEND_FIFO)) u_blend (
        .clk      (clk),
        .rst      (rst),
        .blend    (blend),
        .blend_mode(blend_mode),
        .dither   (dither),
        .in_valid (px_valid),
        .in_ready (px_ready),
        .in_addr  (px_addr),
        .in_color (px_color),
        .in_alpha (px_alpha),
        .in_dither(px_dither),
        .req_valid(out_valid),
        .read_ready(out_ready_read),
        .write_ready(out_ready_write),
        .req_write(out_write),
        .req_addr (out_addr),
        .req_wdata(out_wdata),
        .rsp_valid(rsp_valid && blend_reading),
        .rsp_rdata(rsp_rdata),
        .reading  (blend_reading),
        .busy     (blend_busy)
    );

    rast_depth #(.WORDS(DEPTH_WORDS)) u_depth (
        .clk     (clk),
        .rst     (rst),
        .clear   (clear),
        .clear_value(depth_clear),
        .clearing(clearing),
        .rd_addr (depth_raddr),
        .rd_data (depth_rdata),
        .wr_en   (depth_wr),
        .wr_addr (depth_waddr),
        .wr_data (depth_wdata)
    );

    rast_cache #(.AW(AW), .BLOCK(BLOCK), .SETS(CACHE_SETS)) u_cache (
        .clk      (clk),
        .rst      (rst),
        .flush    (tex_flush),
        .busy     (cache_busy),
        .fetches  (fetches),
        .fetched  (fetched),
        .lk_valid (lk_valid),
        .lk_need  (lk_need),
        .lk_block (lk_block),
        .lk_top   (lk_top),
        .lk_word  (lk_word),
        .lk_hit   (lk_hit),
        .lk_data  (lk_data),
        .lk_miss  (lk_miss),
        .req_valid(fetch_valid),
        .req_ready(fetch_ready),
        .req_addr (fetch_addr),
        .rsp_valid(rsp_valid && !blend_reading),
        .rsp_rdata(rsp_rdata)
    );

    // The cache's reads and the pixels share the way to the memory, and
    // while the cache has reads to ask for, they go first: a block is 64
    // words next to each other, which the memory reads in one go if nothing
    // comes in between. The pixels meanwhile collect in the FIFOs and then
    // leave in one go as well.
    //
    // The memory's answers carry no name, and there are two who read: the
    // cache and, for blended pixels, rast_blend. So they never have reads on
    // the way at the same time. The cache's reads wait while rast_blend's
    // are out (`blend_reading`), and rast_blend's wait from the clock after
    // the cache has noticed that it must fetch until it has all its answers
    // (`cache_busy`). If both start in the same clock, rast_blend's read is
    // out first and the cache waits.
    wire pipe_ready;
    wire to_fetch = fetch_valid && !blend_reading;
    wire to_out   = !fetch_valid && out_valid && (out_write || !cache_busy);

    assign fetch_ready = pipe_ready && !blend_reading;
    assign out_ready_write = pipe_ready && !fetch_valid;
    assign out_ready_read  = pipe_ready && !fetch_valid && !cache_busy;

    pipe_reg #(.WIDTH(1 + AW + 16), .REGISTER_READY(1'b1)) u_pipe (
        .clk      (clk),
        .rst      (rst),
        .in_data  (to_fetch ? {1'b0, fetch_addr, 16'd0} : {out_write, out_addr, out_wdata}),
        .in_valid (to_fetch || to_out),
        .in_ready (pipe_ready),
        .out_data ({req_write, req_addr, req_wdata}),
        .out_valid(req_valid),
        .out_ready(req_ready)
    );
endmodule
