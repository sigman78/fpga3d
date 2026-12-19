// The rasteriser: draws triangles, in one colour or with the colour changing
// evenly from corner to corner, with a depth buffer, on parameters written to
// its registers. The PC works the parameters out (sw/host/raster.py).
//
//   register bus --> rast_regs --> rast_engine --> pipe_reg --> memory writes
//                                    |      ^
//                                    v      |
//                                   rast_depth (the depth buffer, block RAM)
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
    parameter int unsigned DEPTH_WORDS = 320 * 240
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

    output logic          req_valid,  // memory writes
    input  logic          req_ready,
    output logic [AW-1:0] req_addr,
    output logic [15:0]   req_wdata
);
    localparam int unsigned PARAMS = 43;
    localparam int unsigned BANKS  = (DEPTH_WORDS + 1023) / 1024;
    localparam int unsigned DAW    = ((BANKS > 1) ? $clog2(BANKS) : 1) + 10;

    logic                 start, clear, clearing, working;
    logic [16*PARAMS-1:0] params;
    logic [AW-1:0]        dst_base;
    logic [10:0]          dst_w, dst_h;
    logic                 depth_test, depth_write, shade, dither;
    logic [15:0]          color;

    logic [DAW-1:0]       depth_raddr, depth_waddr;
    logic [15:0]          depth_rdata, depth_wdata;
    logic                 depth_wr;

    logic                 eng_valid, eng_ready;
    logic [AW-1:0]        eng_addr;
    logic [15:0]          eng_color;

    rast_regs #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .AW(AW), .PARAMS(PARAMS)) u_regs (
        .working(working || clearing || req_valid),
        .*
    );

    rast_engine #(.AW(AW), .DEPTH_WORDS(DEPTH_WORDS), .DAW(DAW), .PARAMS(PARAMS)) u_engine (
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

    pipe_reg #(.WIDTH(AW + 16), .REGISTER_READY(1'b1)) u_pipe (
        .clk      (clk),
        .rst      (rst),
        .in_data  ({eng_addr, eng_color}),
        .in_valid (eng_valid),
        .in_ready (eng_ready),
        .out_data ({req_addr, req_wdata}),
        .out_valid(req_valid),
        .out_ready(req_ready)
    );
endmodule
