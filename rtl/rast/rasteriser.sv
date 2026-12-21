// The rasteriser: draws triangles with a depth buffer, on parameters written
// to its registers: in one colour or with the colour changing evenly from
// vertex to vertex, and with a texture if wanted, which can be drawn in
// perspective, and from its mip levels where it is small on the screen. The
// PC works the parameters out (sw/host/raster.py).
//
//   register bus --> rast_regs --> rast_engine --> pipe_reg --> memory
//                                    |  ^   | ^       ^           |
//                                    v  |   v |       | reads     | answers
//                             rast_depth    rast_cache -----------+
//                             (depth buffer)    ^
//                                               +---- (keeps what it has read)
//
// The depth buffer is block RAM. Textures are in the memory, and the engine
// asks rast_cache for the words it needs: that keeps 2**CACHE_SETS blocks
// of 64 words in block RAM and reads a block from the memory when a pixel
// needs one that it does not have. Inside the engine, rast_edge follows a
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
    parameter int unsigned CACHE_SETS  = 10     // the texture cache keeps 2**CACHE_SETS blocks of 64 words
) (
    input  logic          clk,
    input  logic          rst,        // synchronous, active high

    input  logic          bus_valid,  // already qualified with this target's address range
    input  logic          bus_write,
    input  logic [7:0]    bus_addr,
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
    localparam int unsigned PARAMS = 62;
    localparam int unsigned TB     = TEX_BITS;
    localparam int unsigned BLOCK  = 6;
    localparam int unsigned BANKS  = (DEPTH_WORDS + 1023) / 1024;
    localparam int unsigned DAW    = ((BANKS > 1) ? $clog2(BANKS) : 1) + 10;

    logic                 start, clear, clearing, working, tex_flush, cache_busy;
    logic                 pixel_in, pixel_out, fetched;   // for the counters
    logic [16*PARAMS-1:0] params;
    logic [AW-1:0]        dst_base;
    logic [10:0]          dst_w, dst_h;
    logic [3:0]           dst_turns;
    logic                 depth_test, depth_write, shade, dither, texture, filter, persp, mip, morton, fog;
    logic                 trilin;
    logic [2:0]           depth_func;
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
    logic [31:0]          fetches;

    logic                      lk_valid, lk_hit, lk_miss;
    logic [3:0]                lk_need;
    logic [3:0][AW-BLOCK-1:0]  lk_block;
    logic [3:0][BLOCK-3:0]     lk_word;
    logic [3:0][15:0]          lk_data;

    logic                 fetch_valid, fetch_ready;
    logic [AW-1:0]        fetch_addr;

    logic [DAW-1:0]       depth_raddr, depth_waddr;
    logic [15:0]          depth_rdata, depth_wdata;
    logic                 depth_wr;

    logic                 eng_valid, eng_ready;
    logic [AW-1:0]        eng_addr;
    logic [15:0]          eng_color;

    rast_regs #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .AW(AW), .TB(TB), .BLOCK(BLOCK), .PARAMS(PARAMS)) u_regs (
        .working(working || clearing || cache_busy || req_valid),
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

    rast_engine #(.AW(AW), .DEPTH_WORDS(DEPTH_WORDS), .DAW(DAW), .TB(TB), .BLOCK(BLOCK), .PARAMS(PARAMS)) u_engine (
        .persp(persp_e),
        .req_valid(eng_valid),
        .req_ready(eng_ready),
        .req_addr (eng_addr),
        .req_wdata(eng_color),
        .*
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
        .lk_word  (lk_word),
        .lk_hit   (lk_hit),
        .lk_data  (lk_data),
        .lk_miss  (lk_miss),
        .req_valid(fetch_valid),
        .req_ready(fetch_ready),
        .req_addr (fetch_addr),
        .rsp_valid(rsp_valid),
        .rsp_rdata(rsp_rdata)
    );

    // The cache's reads and the engine's pixels share the way to the
    // memory, and while the cache has reads to ask for, they go first: a
    // block is 64 words next to each other, which the memory reads in one
    // go if nothing comes in between. The pixels meanwhile collect in the
    // engine's FIFO and then leave in one go as well.
    wire pipe_ready;
    assign fetch_ready = pipe_ready;
    assign eng_ready   = !fetch_valid && pipe_ready;

    pipe_reg #(.WIDTH(1 + AW + 16), .REGISTER_READY(1'b1)) u_pipe (
        .clk      (clk),
        .rst      (rst),
        .in_data  (fetch_valid ? {1'b0, fetch_addr, 16'd0} : {1'b1, eng_addr, eng_color}),
        .in_valid (fetch_valid || eng_valid),
        .in_ready (pipe_ready),
        .out_data ({req_write, req_addr, req_wdata}),
        .out_valid(req_valid),
        .out_ready(req_ready)
    );
endmodule
