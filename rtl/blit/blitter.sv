// The 2D accelerator: fills rectangles, draws their outlines and copies
// rectangles between surfaces in memory, on commands written to its registers.
//
//   register bus --> blit_regs --> blit_engine --> pipe_reg --> memory requests
//                                       ^
//                                       +---- answers to reads
//
// The registers are listed in rtl/blit/blit_regs.sv, how a command becomes
// memory accesses is described in rtl/blit/blit_engine.sv, and what the
// commands mean is defined by the model in sim/models/blit_model.py.
//
// The pipeline register gives the memory side outputs that come straight
// from flip-flops and a `ready` that goes straight into one, at a word per
// clock. `busy` stays high until the last request has left it: from then on
// requests of anybody else, made later, are served later.
module blitter #(
    parameter int unsigned WIDTH  = 320,   // of the surfaces after reset
    parameter int unsigned HEIGHT = 240,
    parameter int unsigned AW     = 24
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

    output logic          req_valid,
    input  logic          req_ready,
    output logic          req_write,
    output logic [AW-1:0] req_addr,
    output logic [15:0]   req_wdata,
    input  logic          rsp_valid,
    input  logic [15:0]   rsp_rdata
);
    logic               start, use_key, working;
    logic [1:0]         op;
    logic [AW-1:0]      dst_base, src_base;
    logic [10:0]        dst_w, dst_h, src_stride;
    logic signed [15:0] x, y;
    logic [15:0]        w, h, src_x, src_y, color, key;

    logic               eng_valid, eng_ready, eng_write;
    logic [AW-1:0]      eng_addr;
    logic [15:0]        eng_wdata;

    blit_regs #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .AW(AW)) u_regs (
        .working(working || req_valid),
        .*
    );

    blit_engine #(.AW(AW)) u_engine (
        .req_valid(eng_valid),
        .req_ready(eng_ready),
        .req_write(eng_write),
        .req_addr (eng_addr),
        .req_wdata(eng_wdata),
        .*
    );

    pipe_reg #(.WIDTH(1 + AW + 16), .REGISTER_READY(1'b1)) u_pipe (
        .clk      (clk),
        .rst      (rst),
        .in_data  ({eng_write, eng_addr, eng_wdata}),
        .in_valid (eng_valid),
        .in_ready (eng_ready),
        .out_data ({req_write, req_addr, req_wdata}),
        .out_valid(req_valid),
        .out_ready(req_ready)
    );
endmodule
