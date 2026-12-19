// ULX3S board wrapper: pads, clocks and reset only. Portable logic lives in rtl/.
// Port names must match boards/ulx3s/ulx3s_v20.lpf.
module top_ulx3s #(
    parameter int unsigned UART_BAUD = 1_000_000  // 25 clocks per bit, exact
) (
    input  logic       clk_25mhz,
    input  logic [6:0] btn,        // btn[0] = PWR (active low), btn[6:1] active high
    output logic [7:0] led,
    output logic [3:0] gpdi_dp,    // video: blue, green, red, clock
    input  logic       ftdi_txd,   // USB serial, named from the FTDI side: PC -> FPGA
    output logic       ftdi_rxd,   // FPGA -> PC
    output logic       wifi_gpio0
);
    // Held high so the on-board ESP32 boots normally (see docs/board/ulx3s-manual.md).
    assign wifi_gpio0 = 1'b1;

    // ---- clocks and reset ------------------------------------------------------
    logic clk_pix;     // 25 MHz pixel clock
    logic clk_shift;   // 125 MHz serialiser clock, 5x clk_pix
    logic pll_locked;

    pll_video u_pll (
        .clkin  (clk_25mhz),
        .clkout0(clk_shift),
        .clkout1(clk_pix),
        .locked (pll_locked)
    );

    // Everything stays in reset until the PLL has locked, and while FIRE1
    // (btn[1]) is held. Each clock domain gets its own synchronised copy.
    wire  arst = !pll_locked || btn[1];
    logic rst_pix, rst_shift;
    reset_sync u_rst_pix   (.clk(clk_pix),   .arst(arst), .rst(rst_pix));
    reset_sync u_rst_shift (.clk(clk_shift), .arst(arst), .rst(rst_shift));

    // ---- video: timing -> test pattern -> DVI ------------------------------------
    logic [9:0] x, y;
    logic       de, hsync, vsync;
    logic [7:0] r, g, b;

    video_timing u_timing (
        .clk(clk_pix), .rst(rst_pix), .x(x), .y(y), .de(de), .hsync(hsync), .vsync(vsync)
    );

    test_pattern u_pattern (.x(x), .y(y), .de(de), .r(r), .g(g), .b(b));

    logic [3:0][1:0] ddr;
    dvi_out u_dvi (
        .clk_pix  (clk_pix),
        .rst_pix  (rst_pix),
        .clk_shift(clk_shift),
        .rst_shift(rst_shift),
        .r        (r),
        .g        (g),
        .b        (b),
        .de       (de),
        .hsync    (~hsync),   // 640x480 @ 60 Hz: both sync pulses are active low
        .vsync    (~vsync),
        .ddr      (ddr)
    );

    gpdi_out u_gpdi (.clk_shift(clk_shift), .ddr(ddr), .gpdi_dp(gpdi_dp));

    // ---- UART echo: every byte from the PC is sent straight back -----------------
    // Runs on the 25 MHz clock for now. A FIFO sits between receiver and
    // transmitter: the PC's baud clock and ours are separate oscillators, so
    // in an unbroken stream the echo slowly falls behind (measured: about one
    // byte in 7000 at 1 Mbaud) and the backlog has to go somewhere. The
    // receiver cannot be paused; if the FIFO ever fills, the byte is dropped.
    logic [7:0] rx_data, tx_data;
    logic       rx_valid, tx_valid, tx_ready;

    uart_rx #(.CLK_HZ(25_000_000), .BAUD(UART_BAUD)) u_uart_rx (
        .clk(clk_pix), .rst(rst_pix), .rxd(ftdi_txd), .data(rx_data), .valid(rx_valid)
    );

    /* verilator lint_off PINCONNECTEMPTY */
    fifo_sync #(.WIDTH(8), .DEPTH(1024)) u_echo_fifo (
        .clk      (clk_pix),
        .rst      (rst_pix),
        .in_data  (rx_data),
        .in_valid (rx_valid),
        .in_ready (),
        .out_data (tx_data),
        .out_valid(tx_valid),
        .out_ready(tx_ready)
    );
    /* verilator lint_on PINCONNECTEMPTY */

    uart_tx #(.CLK_HZ(25_000_000), .BAUD(UART_BAUD)) u_uart_tx (
        .clk  (clk_pix),
        .rst  (rst_pix),
        .data (tx_data),
        .valid(tx_valid),
        .ready(tx_ready),
        .txd  (ftdi_rxd)
    );

    // ---- life sign: LEDs count on the pixel clock --------------------------------
    blinky u_blinky (.clk(clk_pix), .rst(rst_pix), .led(led));

    // Buttons not used yet; referencing them keeps lint quiet.
    wire _unused = &{1'b0, btn[6:2], btn[0]};
endmodule
