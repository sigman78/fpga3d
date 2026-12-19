// ULX3S board wrapper: clocks, reset, pads and the DVI output stage. The
// system itself is rtl/vgafpga_core.sv.
// Port names must match boards/ulx3s/ulx3s_v20.lpf.
module top_ulx3s #(
    parameter int unsigned SYS_DIV          = 6,          // system clock = 500 MHz / SYS_DIV, see pll_sys.sv
    parameter int unsigned UART_BAUD        = 3_000_000,  // 28 clocks per bit: 2.976 Mbaud really
    parameter int unsigned SDRAM_PHASE_DEG  = 255,        // delay of the SDRAM clock pin, see sdram_pads.sv
    parameter int unsigned SDRAM_READ_DELAY = 6           // see sdram_pads.sv
) (
    input  logic       clk_25mhz,
    input  logic [6:0] btn,        // btn[0] = PWR (active low), btn[6:1] active high
    output logic [7:0] led,
    output logic [3:0] gpdi_dp,    // video: blue, green, red, clock
    input  logic       ftdi_txd,   // USB serial, named from the FTDI side: PC -> FPGA
    output logic       ftdi_rxd,   // FPGA -> PC
    output logic        sdram_clk,
    output logic        sdram_cke,
    output logic        sdram_csn,
    output logic        sdram_rasn,
    output logic        sdram_casn,
    output logic        sdram_wen,
    output logic [1:0]  sdram_ba,
    output logic [12:0] sdram_a,
    output logic [1:0]  sdram_dqm,
    inout  wire  [15:0] sdram_d,
    output logic       wifi_gpio0
);
    // Held high so the on-board ESP32 boots normally (see docs/board/ulx3s-manual.md).
    assign wifi_gpio0 = 1'b1;

    // ---- clocks and reset ------------------------------------------------------
    logic clk_sys;     // 83.3 MHz: host port, memory
    logic clk_pix;     // 25 MHz pixel clock
    logic clk_shift;   // 125 MHz serialiser clock, 5x clk_pix
    logic clk_sdram;   // the same, delayed: the SDRAM's clock pin
    logic pll_locked;

    pll_sys #(.SYS_DIV(SYS_DIV), .SDRAM_PHASE_DEG(SDRAM_PHASE_DEG)) u_pll (
        .clk_25mhz(clk_25mhz),
        .clk_sys  (clk_sys),
        .clk_shift(clk_shift),
        .clk_pix  (clk_pix),
        .clk_sdram(clk_sdram),
        .locked   (pll_locked)
    );

    // Everything stays in reset until the PLL has locked, and while FIRE1
    // (btn[1]) is held. Each clock domain gets its own synchronised copy.
    wire  arst = !pll_locked || btn[1];
    logic rst_sys, rst_pix, rst_shift;
    reset_sync u_rst_sys   (.clk(clk_sys),   .arst(arst), .rst(rst_sys));
    reset_sync u_rst_pix   (.clk(clk_pix),   .arst(arst), .rst(rst_pix));
    reset_sync u_rst_shift (.clk(clk_shift), .arst(arst), .rst(rst_shift));

    // ---- the picture goes out as DVI over the GPDI connector ---------------------
    logic [7:0] r, g, b;
    logic       de, hsync, vsync;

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

    // ---- the system: host port, registers, SDRAM controller, video picture -------
    // On clk_sys and clk_pix. What it gets from the outside (buttons, serial
    // input) it synchronises itself.
    logic [7:0]  led_value;
    logic        led_override;
    logic        ctl_csn, ctl_rasn, ctl_casn, ctl_wen, ctl_dq_oe;
    logic [1:0]  ctl_ba, ctl_dqm;
    logic [12:0] ctl_a;
    logic [15:0] ctl_dq_out, ctl_dq_in;

    vgafpga_core #(
        .CLK_HZ           (500_000_000 / SYS_DIV),
        .UART_BAUD        (UART_BAUD),
        .SDRAM_CAS_LATENCY(2),
        .SDRAM_READ_DELAY (SDRAM_READ_DELAY)
    ) u_core (
        .clk         (clk_sys),
        .rst         (rst_sys),
        .clk_pix     (clk_pix),
        .rst_pix     (rst_pix),
        .uart_rxd    (ftdi_txd),
        .uart_txd    (ftdi_rxd),
        .buttons     (btn),
        .led_value   (led_value),
        .led_override(led_override),
        .video_r     (r),
        .video_g     (g),
        .video_b     (b),
        .video_de    (de),
        .video_hsync (hsync),
        .video_vsync (vsync),
        .sdram_csn   (ctl_csn),
        .sdram_rasn  (ctl_rasn),
        .sdram_casn  (ctl_casn),
        .sdram_wen   (ctl_wen),
        .sdram_ba    (ctl_ba),
        .sdram_a     (ctl_a),
        .sdram_dqm   (ctl_dqm),
        .sdram_dq_out(ctl_dq_out),
        .sdram_dq_oe (ctl_dq_oe),
        .sdram_dq_in (ctl_dq_in)
    );

    sdram_pads u_sdram_pads (
        .clk       (clk_sys),
        .clk_sdram (clk_sdram),
        .csn       (ctl_csn),
        .rasn      (ctl_rasn),
        .casn      (ctl_casn),
        .wen       (ctl_wen),
        .ba        (ctl_ba),
        .a         (ctl_a),
        .dqm       (ctl_dqm),
        .dq_out    (ctl_dq_out),
        .dq_oe     (ctl_dq_oe),
        .dq_in     (ctl_dq_in),
        .sdram_clk (sdram_clk),
        .sdram_cke (sdram_cke),
        .sdram_csn (sdram_csn),
        .sdram_rasn(sdram_rasn),
        .sdram_casn(sdram_casn),
        .sdram_wen (sdram_wen),
        .sdram_ba  (sdram_ba),
        .sdram_a   (sdram_a),
        .sdram_dqm (sdram_dqm),
        .sdram_d   (sdram_d)
    );

    // ---- life sign: LEDs count on the pixel clock, unless the PC takes them over --
    logic [7:0] led_count;
    blinky u_blinky (.clk(clk_pix), .rst(rst_pix), .led(led_count));
    assign led = led_override ? led_value : led_count;
endmodule
