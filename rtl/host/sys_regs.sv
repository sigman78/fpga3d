// System registers: the first target on the register bus. A handful of
// registers that let the PC check the link and see signs of life.
//
//   0x0000 ID       read only   fixed value, to check the PC is talking to this design
//   0x0004 SCRATCH  read/write  32 bits that do nothing, for link tests
//   0x0008 LED      read/write  [7:0] the eight LEDs, 1 = lit; all dark after reset
//   0x000C BUTTONS  read only   [6:0] button levels
//   0x0010 FRAMES   read only   video frames since reset
//   0x0014 STATUS   read/clear  [0] a byte received over the UART was dropped; write 1 to clear
//   0x0018 LINKS    read only   [0] the FT232H link is in this design (0 in designs before it, too)
//   0x001C FT_TAKEN read only   bytes taken from the FT232H link since reset, modulo 2^32: compared with what
//                               the PC sent, it shows a byte lost or doubled on the wires
//   0x0020 FT_GIVEN read only   bytes given to it
//
// Any other address reads as zero and ignores writes. Keep this table in step
// with sw/host/hostlink.py.
//
// Every access completes in the clock it is requested: bus_ready is always
// high and bus_rdata follows bus_addr with no clock in between.
module sys_regs #(
    parameter logic [31:0] ID = 32'h5647_0001,  // "VG", version 1
    parameter bit FT_LINK = 1'b0                // for LINKS
) (
    input  logic        clk,
    input  logic        rst,          // synchronous, active high

    input  logic        bus_valid,
    input  logic        bus_write,
    input  logic [15:0] bus_addr,
    input  logic [31:0] bus_wdata,
    output logic        bus_ready,
    output logic [31:0] bus_rdata,

    input  logic [6:0]  buttons,      // already synchronised to clk
    input  logic        frame_tick,   // one clock per video frame
    input  logic        rx_overflow,  // one clock per dropped byte
    input  logic        ft_rx_byte,   // one clock per byte over the FT232H link: from the PC
    input  logic        ft_tx_byte,   //   and to it

    output logic [7:0]  led_value
);
    localparam logic [15:0] A_ID      = 16'h0000;
    localparam logic [15:0] A_SCRATCH = 16'h0004;
    localparam logic [15:0] A_LED     = 16'h0008;
    localparam logic [15:0] A_BUTTONS = 16'h000C;
    localparam logic [15:0] A_FRAMES  = 16'h0010;
    localparam logic [15:0] A_STATUS  = 16'h0014;
    localparam logic [15:0] A_LINKS   = 16'h0018;
    localparam logic [15:0] A_TAKEN   = 16'h001C;
    localparam logic [15:0] A_GIVEN   = 16'h0020;

    logic [31:0] scratch;
    logic [7:0]  led_reg;
    logic [31:0] frames;
    logic        overflow;
    logic [31:0] ft_taken, ft_given;

    assign bus_ready = 1'b1;
    assign led_value = led_reg;

    always_comb begin
        unique case (bus_addr)
            A_ID:      bus_rdata = ID;
            A_SCRATCH: bus_rdata = scratch;
            A_LED:     bus_rdata = {24'd0, led_reg};
            A_BUTTONS: bus_rdata = {25'd0, buttons};
            A_FRAMES:  bus_rdata = frames;
            A_STATUS:  bus_rdata = {31'd0, overflow};
            A_LINKS:   bus_rdata = {31'd0, FT_LINK};
            A_TAKEN:   bus_rdata = ft_taken;
            A_GIVEN:   bus_rdata = ft_given;
            default:   bus_rdata = '0;
        endcase
    end

    wire wr = bus_valid && bus_write;

    always_ff @(posedge clk) begin
        if (rst) begin
            scratch  <= '0;
            led_reg  <= '0;
            frames   <= '0;
            overflow <= 1'b0;
            ft_taken <= '0;
            ft_given <= '0;
        end else begin
            if (wr && bus_addr == A_SCRATCH) scratch <= bus_wdata;
            if (wr && bus_addr == A_LED)     led_reg <= bus_wdata[7:0];

            if (frame_tick) frames <= frames + 32'd1;
            if (ft_rx_byte) ft_taken <= ft_taken + 32'd1;
            if (ft_tx_byte) ft_given <= ft_given + 32'd1;

            // A new overflow in the same clock as the clearing write wins.
            if (wr && bus_addr == A_STATUS && bus_wdata[0]) overflow <= 1'b0;
            if (rx_overflow) overflow <= 1'b1;
        end
    end
endmodule
