// Registers of the rasteriser, a target on the register bus.
//
//   +0x00 RAST_CTRL      write  [0] set the whole depth buffer to "far";
//                               any write also starts the parameter list afresh
//                        read   [0] busy
//   +0x04 RAST_DST_BASE  [23:0] memory word address of the destination surface
//   +0x08 RAST_DST_SIZE  [26:16] its height, [10:0] its width, in pixels; at most 1024
//   +0x0C RAST_MODE      [0] depth test: draw a pixel only if it is nearer than
//                            the depth buffer's value there
//                        [1] depth write: a drawn pixel's depth goes into the buffer
//   +0x10 RAST_PARAM     write  [15:0] the next parameter word of a trapezoid;
//                               the 19th starts the drawing
//                        read   [4:0] how many words of the list are there
//
// The parameter words, in order (sim/models/raster_model.py says what the
// rasteriser does with them, and has the same list as P_ names):
//    0      colour
//    1, 2   first row; number of rows
//    3..7   left edge:  x in the first row, step, remainder, n, d
//    8..12  right edge: the same
//   13, 14  depth of the first row's first pixel, low and high half (16.16)
//   15, 16  what is added to that per row
//   17, 18  what is added per pixel along a row
//
// Keep this in step with sw/host/raster.py and sim/models/raster_model.py.
//
// A write to any of these registers waits until the drawing before it has
// finished (bus_ready stays low meanwhile), so trapezoids can be sent one
// after another without asking. Reads never wait. After reset: 320x240 at
// address 0, depth test and depth write on.
module rast_regs #(
    parameter int unsigned WIDTH  = 320,   // of the surface after reset
    parameter int unsigned HEIGHT = 240,
    parameter int unsigned AW     = 24,
    parameter int unsigned PARAMS = 19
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

    input  logic                   working,    // drawing or clearing
    output logic                   busy,       // from the clock after the write that started it,
                                               //   until the clock after `working` has ended

    output logic                   start,      // one clock: draw the trapezoid in `params`
    output logic                   clear,      // one clock: clear the depth buffer
    output logic [16*PARAMS-1:0]   params,     // word k is params[16*k +: 16]

    output logic [AW-1:0]          dst_base,
    output logic [10:0]            dst_w,
    output logic [10:0]            dst_h,
    output logic                   depth_test,
    output logic                   depth_write
);
    localparam logic [7:0] A_CTRL     = 8'h00;
    localparam logic [7:0] A_DST_BASE = 8'h04;
    localparam logic [7:0] A_DST_SIZE = 8'h08;
    localparam logic [7:0] A_MODE     = 8'h0C;
    localparam logic [7:0] A_PARAM    = 8'h10;

    // An 11-bit size field, stopped at 1024.
    function automatic logic [10:0] size(input logic [10:0] field);
        return field[10] ? 11'd1024 : field;
    endfunction

    logic [4:0] count;   // parameter words received

    // `start` and `clear` are registers, so the engine sees them one clock
    // after the write; `busy` covers that clock too. `working` is gathered
    // from all over the rasteriser (the depth buffer's part of it sits among
    // 75 block RAMs), so it goes through a flip-flop of its own here before
    // it travels on to the bus and to the rest of the system.
    logic working_q;

    assign busy      = working_q || start || clear;
    assign bus_ready = !(bus_write && busy);

    always_ff @(posedge clk) working_q <= !rst && (working || start || clear);

    always_ff @(posedge clk) begin
        start <= 1'b0;
        clear <= 1'b0;
        if (rst) begin
            count       <= '0;
            dst_base    <= '0;
            dst_w       <= 11'(WIDTH);
            dst_h       <= 11'(HEIGHT);
            depth_test  <= 1'b1;
            depth_write <= 1'b1;
        end else if (bus_valid && bus_write && !busy) begin
            unique case (bus_addr)
                A_CTRL: begin
                    clear <= bus_wdata[0];
                    count <= '0;
                end
                A_DST_BASE: dst_base <= bus_wdata[AW-1:0];
                A_DST_SIZE: begin
                    dst_w <= size(bus_wdata[10:0]);
                    dst_h <= size(bus_wdata[26:16]);
                end
                A_MODE: {depth_write, depth_test} <= bus_wdata[1:0];
                A_PARAM: begin
                    // Each word pushes the ones before it down, so that after
                    // the last one the first is at the bottom.
                    params <= {bus_wdata[15:0], params[16*PARAMS-1:16]};
                    if (count == 5'(PARAMS - 1)) begin
                        count <= '0;
                        start <= 1'b1;
                    end else begin
                        count <= count + 5'd1;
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
            A_MODE:     bus_rdata = {30'd0, depth_write, depth_test};
            A_PARAM:    bus_rdata = {27'd0, count};
            default:    bus_rdata = '0;
        endcase
    end
endmodule
