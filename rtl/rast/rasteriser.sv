// The rasteriser: draws triangles with a depth buffer, on parameters written
// to its registers: in one colour or with the colour changing evenly from
// corner to corner, and with a texture if wanted, which can be drawn in
// perspective, and from smaller copies of itself where it is small on the
// screen. The PC works the parameters out (sw/host/raster.py).
//
//   register bus --> rast_regs --> rast_engine --> pipe_reg --> memory
//                        |           |  ^    ^        ^           |
//                        |           v  |    |        |           |
//                        |    rast_depth    rast_tex  |           |
//                        |    (depth buffer)   ^      | reads     | answers
//                        |                     |      |           |
//                        +-----------------> rast_texload <-------+
//
// The depth buffer and the texture store are block RAM. The texture store
// holds one texture, with its smaller copies if it has them, which
// rast_texload copies from the memory when told to. Inside the engine,
// rast_edge follows a triangle's edges, a rast_attr steps each value that
// changes across it, and rast_persp (with rast_recip) divides for the place
// in the texture and chooses among the copies.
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
    parameter int unsigned TEX_BITS    = 8      // the largest texture is 2**TEX_BITS texels a side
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
    localparam int unsigned BANKS  = (DEPTH_WORDS + 1023) / 1024;
    localparam int unsigned DAW    = ((BANKS > 1) ? $clog2(BANKS) : 1) + 10;

    logic                 start, clear, clearing, working, tex_load, loading;
    logic [16*PARAMS-1:0] params;
    logic [AW-1:0]        dst_base;
    logic [10:0]          dst_w, dst_h;
    logic                 depth_test, depth_write, shade, dither, texture, filter, persp, mip;
    logic [15:0]          color;
    logic [AW-1:0]        tex_base;
    logic [3:0]           tex_n;
    logic                 tex_levels;

    logic [3:0]           tex_k;
    logic [TB-1:0]        tex_u0, tex_v0, tex_u1, tex_v1;
    logic [15:0]          tex_t00, tex_t01, tex_t10, tex_t11;
    logic                 tex_wr;
    logic [3:0]           tex_wr_k;
    logic [TB-1:0]        tex_wr_u, tex_wr_v;
    logic [15:0]          tex_wr_data;

    logic                 load_valid, load_ready;
    logic [AW-1:0]        load_addr;

    logic [DAW-1:0]       depth_raddr, depth_waddr;
    logic [15:0]          depth_rdata, depth_wdata;
    logic                 depth_wr;

    logic                 eng_valid, eng_ready;
    logic [AW-1:0]        eng_addr;
    logic [15:0]          eng_color;

    rast_regs #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .AW(AW), .TB(TB), .PARAMS(PARAMS)) u_regs (
        .working(working || clearing || loading || tex_wr || req_valid),
        .*
    );

    rast_engine #(.AW(AW), .DEPTH_WORDS(DEPTH_WORDS), .DAW(DAW), .TB(TB), .PARAMS(PARAMS)) u_engine (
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
        .clearing(clearing),
        .rd_addr (depth_raddr),
        .rd_data (depth_rdata),
        .wr_en   (depth_wr),
        .wr_addr (depth_waddr),
        .wr_data (depth_wdata)
    );

    rast_tex #(.TB(TB)) u_tex (
        .clk    (clk),
        .wr_en  (tex_wr),
        .wr_k   (tex_wr_k),
        .wr_u   (tex_wr_u),
        .wr_v   (tex_wr_v),
        .wr_data(tex_wr_data),
        .k      (tex_k),
        .u0     (tex_u0),
        .v0     (tex_v0),
        .u1     (tex_u1),
        .v1     (tex_v1),
        .t00    (tex_t00),
        .t01    (tex_t01),
        .t10    (tex_t10),
        .t11    (tex_t11)
    );

    rast_texload #(.AW(AW), .TB(TB)) u_texload (
        .clk      (clk),
        .rst      (rst),
        .load     (tex_load),
        .n        (tex_n),
        .levels   (tex_levels),
        .base     (tex_base),
        .loading  (loading),
        .req_valid(load_valid),
        .req_ready(load_ready),
        .req_addr (load_addr),
        .rsp_valid(rsp_valid),
        .rsp_rdata(rsp_rdata),
        .wr_en    (tex_wr),
        .wr_k     (tex_wr_k),
        .wr_u     (tex_wr_u),
        .wr_v     (tex_wr_v),
        .wr_data  (tex_wr_data)
    );

    // Loading and drawing never happen at the same time (each is a command,
    // and a command waits for the one before), so the two share the way to
    // the memory: the loader's reads while it is loading, else the pixels.
    wire pipe_ready;
    assign load_ready = loading && pipe_ready;
    assign eng_ready  = !loading && pipe_ready;

    pipe_reg #(.WIDTH(1 + AW + 16), .REGISTER_READY(1'b1)) u_pipe (
        .clk      (clk),
        .rst      (rst),
        .in_data  (loading ? {1'b0, load_addr, 16'd0} : {1'b1, eng_addr, eng_color}),
        .in_valid (loading ? load_valid : eng_valid),
        .in_ready (pipe_ready),
        .out_data ({req_write, req_addr, req_wdata}),
        .out_valid(req_valid),
        .out_ready(req_ready)
    );
endmodule
