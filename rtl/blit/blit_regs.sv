// Registers of the 2D accelerator, a target on the register bus.
//
//   +0x00 BLT_CTRL       write  [1:0] command: 1 FILL, 2 BOX, 3 COPY (0: none)
//                               [4]   COPY only: leave out source pixels of the key colour
//                        read   [0]   busy
//   +0x04 BLT_DST_BASE   [23:0] memory word address of the destination surface
//   +0x08 BLT_DST_SIZE   [26:16] its height, [10:0] its width, in pixels; at most 1024
//   +0x0C BLT_SRC_BASE   [23:0] memory word address of the source surface
//   +0x10 BLT_SRC_STRIDE [10:0] width of the source surface; at most 1024
//   +0x14 BLT_XY         [31:16] y, [15:0] x of the rectangle's top left corner
//                               in the destination; signed
//   +0x18 BLT_SIZE       [31:16] height, [15:0] width of the rectangle
//   +0x1C BLT_SRC_XY     [31:16] y, [15:0] x of the top left corner of the
//                               rectangle copied from, in the source
//   +0x20 BLT_COLOR      [15:0] colour for FILL and BOX
//   +0x24 BLT_KEY        [15:0] key colour
//
// Keep this table in step with sw/host/gfx.py and sim/models/blit_model.py;
// the model also says exactly what each command does.
//
// A write to any of these registers waits until the command before it has
// finished (bus_ready stays low meanwhile), so commands can be sent one after
// another without asking, and a command's registers cannot change under it.
// Reads never wait. A size above 1024 is stored as 1024.
module blit_regs #(
    parameter int unsigned WIDTH  = 320,   // of the surfaces after reset
    parameter int unsigned HEIGHT = 240,
    parameter int unsigned AW     = 24
) (
    input  logic               clk,
    input  logic               rst,        // synchronous, active high

    input  logic               bus_valid,  // already qualified with this target's address range
    input  logic               bus_write,
    input  logic [7:0]         bus_addr,
    input  logic [31:0]        bus_wdata,
    output logic               bus_ready,
    output logic [31:0]        bus_rdata,

    input  logic               working,    // a command is being carried out
    output logic               busy,       // the same, from the clock after the command's write

    output logic               start,      // one clock: carry out `op`
    output logic [1:0]         op,
    output logic               use_key,

    output logic [AW-1:0]      dst_base,
    output logic [10:0]        dst_w,
    output logic [10:0]        dst_h,
    output logic [AW-1:0]      src_base,
    output logic [10:0]        src_stride,
    output logic signed [15:0] x,
    output logic signed [15:0] y,
    output logic [15:0]        w,
    output logic [15:0]        h,
    output logic [15:0]        src_x,
    output logic [15:0]        src_y,
    output logic [15:0]        color,
    output logic [15:0]        key
);
    localparam logic [7:0] A_CTRL       = 8'h00;
    localparam logic [7:0] A_DST_BASE   = 8'h04;
    localparam logic [7:0] A_DST_SIZE   = 8'h08;
    localparam logic [7:0] A_SRC_BASE   = 8'h0C;
    localparam logic [7:0] A_SRC_STRIDE = 8'h10;
    localparam logic [7:0] A_XY         = 8'h14;
    localparam logic [7:0] A_SIZE       = 8'h18;
    localparam logic [7:0] A_SRC_XY     = 8'h1C;
    localparam logic [7:0] A_COLOR      = 8'h20;
    localparam logic [7:0] A_KEY        = 8'h24;

    // An 11-bit size field, stopped at 1024.
    function automatic logic [10:0] size(input logic [10:0] field);
        return field[10] ? 11'd1024 : field;
    endfunction

    // `start` is a register, so the engine sees the command one clock after
    // the write; `busy` covers that clock too.
    assign busy      = working || start;
    assign bus_ready = !(bus_write && busy);

    always_ff @(posedge clk) begin
        start <= 1'b0;
        if (rst) begin
            op         <= 2'd0;
            use_key    <= 1'b0;
            dst_base   <= '0;
            dst_w      <= 11'(WIDTH);
            dst_h      <= 11'(HEIGHT);
            src_base   <= '0;
            src_stride <= 11'(WIDTH);
            x          <= '0;
            y          <= '0;
            w          <= '0;
            h          <= '0;
            src_x      <= '0;
            src_y      <= '0;
            color      <= '0;
            key        <= '0;
        end else if (bus_valid && bus_write && !busy) begin
            unique case (bus_addr)
                A_CTRL: begin
                    start   <= (bus_wdata[1:0] != 2'd0);
                    op      <= bus_wdata[1:0];
                    use_key <= bus_wdata[4];
                end
                A_DST_BASE:   dst_base   <= bus_wdata[AW-1:0];
                A_DST_SIZE:   begin
                    dst_w <= size(bus_wdata[10:0]);
                    dst_h <= size(bus_wdata[26:16]);
                end
                A_SRC_BASE:   src_base   <= bus_wdata[AW-1:0];
                A_SRC_STRIDE: src_stride <= size(bus_wdata[10:0]);
                A_XY:         {y, x}         <= bus_wdata;
                A_SIZE:       {h, w}         <= bus_wdata;
                A_SRC_XY:     {src_y, src_x} <= bus_wdata;
                A_COLOR:      color      <= bus_wdata[15:0];
                A_KEY:        key        <= bus_wdata[15:0];
                default:      ;
            endcase
        end
    end

    always_comb begin
        unique case (bus_addr)
            A_CTRL:       bus_rdata = {31'd0, busy};
            A_DST_BASE:   bus_rdata = 32'(dst_base);
            A_DST_SIZE:   bus_rdata = {5'd0, dst_h, 5'd0, dst_w};
            A_SRC_BASE:   bus_rdata = 32'(src_base);
            A_SRC_STRIDE: bus_rdata = {21'd0, src_stride};
            A_XY:         bus_rdata = {y, x};
            A_SIZE:       bus_rdata = {h, w};
            A_SRC_XY:     bus_rdata = {src_y, src_x};
            A_COLOR:      bus_rdata = {16'd0, color};
            A_KEY:        bus_rdata = {16'd0, key};
            default:      bus_rdata = '0;
        endcase
    end
endmodule
