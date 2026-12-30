// Framebuffer registers, a target on the register bus.
//
//   +0x00 FB_CTRL    read/write  [0] 1: show the framebuffer, 0: show the test pattern.
//                                0 after a reset, and 1 as soon as the start screen is in the memory
//                                (rtl/video/start_screen.sv, about a millisecond later), unless
//                                this register has been written before that
//   +0x04 FB_BASE    read/write  [23:0] memory word address of the top left pixel;
//                                takes effect at the start of the next frame
//   +0x08 FB_STATUS  read        [0] a line arrived too late since this was last cleared
//                    write       [0] 1: clear it
//   +0x0C FB_SIZE    read only   [31:16] height, [15:0] width, in pixels
//
// Keep this table in step with sw/host/hostlink.py.
//
// A pixel is one 16-bit memory word, RGB565; lines follow each other without
// gaps, so pixel (x, y) is at FB_BASE + y * width + x.
module fb_regs #(
    parameter int unsigned WIDTH  = 320,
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

    input  logic          start_there, // one clock: the start screen is in the memory
    output logic          show,
    output logic [AW-1:0] base,
    input  logic          overrun     // one clock: a line arrived too late
);
    localparam logic [7:0] A_CTRL   = 8'h00;
    localparam logic [7:0] A_BASE   = 8'h04;
    localparam logic [7:0] A_STATUS = 8'h08;
    localparam logic [7:0] A_SIZE   = 8'h0C;

    logic late;
    logic chosen;     // the PC has said what to show

    always_ff @(posedge clk) begin
        if (rst) begin
            show   <= 1'b0;
            base   <= '0;
            late   <= 1'b0;
            chosen <= 1'b0;
        end else begin
            if (start_there && !chosen) show <= 1'b1;
            if (bus_valid && bus_write) begin
                unique case (bus_addr)
                    A_CTRL:   {show, chosen} <= {bus_wdata[0], 1'b1};
                    A_BASE:   base <= bus_wdata[AW-1:0];
                    A_STATUS: if (bus_wdata[0]) late <= 1'b0;
                    default:  ;
                endcase
            end
            if (overrun) late <= 1'b1;  // wins over a clear in the same clock
        end
    end

    assign bus_ready = 1'b1;

    always_comb begin
        unique case (bus_addr)
            A_CTRL:   bus_rdata = {31'd0, show};
            A_BASE:   bus_rdata = 32'(base);
            A_STATUS: bus_rdata = {31'd0, late};
            A_SIZE:   bus_rdata = {16'(HEIGHT), 16'(WIDTH)};
            default:  bus_rdata = '0;
        endcase
    end

    wire _unused = &{1'b0, bus_wdata[31:AW]};
endmodule
