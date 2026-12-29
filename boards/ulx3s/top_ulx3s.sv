// ULX3S board wrapper: clocks, reset, pads and the DVI output stage. The
// system itself is rtl/vgafpga_core.sv.
// Port names must match boards/ulx3s/ulx3s_v20.lpf.
module top_ulx3s #(
    parameter int unsigned SYS_DIV          = 6,          // system clock = 500 MHz / SYS_DIV, see pll_sys.sv
    parameter int unsigned UART_BAUD        = 3_000_000,  // 28 clocks per bit: 2.976 Mbaud really
    parameter int unsigned SDRAM_PHASE_DEG  = 255,        // delay of the SDRAM clock pin, see sdram_pads.sv
    parameter int unsigned SDRAM_READ_DELAY = 6,          // see sdram_pads.sv
    parameter bit          FT_LINK          = 1'b1,       // the FT232H link on J1; 0: its pins do nothing
    parameter int unsigned FT_DELAY         = 32,         // see ft245_pads.sv
    parameter int unsigned FT_READ_CLOCKS   = 4           // see rtl/host/ft245_bus.sv
) (
    input  logic       clk_25mhz,
    input  logic [6:0] btn,        // btn[0] = PWR (active low), btn[6:1] active high
    output logic [7:0] led,
    output logic [3:0] gpdi_dp,    // video: blue, green, red, clock
    input  logic       ftdi_txd,   // USB serial, named from the FTDI side: PC -> FPGA
    output logic       ftdi_rxd,   // FPGA -> PC
    // The FT232H breakout on J1, boards/ulx3s/ft245.lpf (docs/ft232h-link.md).
    input  logic        ft_clk,    // 60 MHz from the FT232H, while a PC program has its mode on
    inout  wire  [7:0]  ft_data,
    input  logic        ft_rxf_n,  // pulled up in the FPGA: without the breakout nothing is ever read
    input  logic        ft_txe_n,
    output logic        ft_rd_n,
    output logic        ft_wr_n,
    output logic        ft_oe_n,
    output logic        ft_siwu_n,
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

    // ---- the FT232H link's pins ----------------------------------------------------
    logic [7:0] ft_data_in, ft_data_out;
    logic       ft_data_oe, ft_rxf_n_in, ft_txe_n_in;
    ft245_pads #(.DELAY(FT_DELAY)) u_ft_pads (
        .ft_data, .ft_rxf_n, .ft_txe_n,
        .data_in(ft_data_in), .data_out(ft_data_out), .data_oe(ft_data_oe), .rxf_n(ft_rxf_n_in), .txe_n(ft_txe_n_in)
    );
    assign ft_siwu_n = 1'b1;   // "send immediately" is not used

    // ---- the system: host ports, registers, SDRAM controller, video picture -------
    // On clk_sys and clk_pix. What it gets from the outside (buttons, serial
    // input) it synchronises itself.
    logic        ctl_csn, ctl_rasn, ctl_casn, ctl_wen, ctl_dq_oe;
    logic [1:0]  ctl_ba, ctl_dqm;
    logic [12:0] ctl_a;
    logic [15:0] ctl_dq_out, ctl_dq_in;

    vgafpga_core #(
        .CLK_HZ           (500_000_000 / SYS_DIV),
        .UART_BAUD        (UART_BAUD),
        .FT_LINK          (FT_LINK),
        .FT_READ_CLOCKS   (FT_READ_CLOCKS),
        .SDRAM_CAS_LATENCY(2),
        .SDRAM_READ_DELAY (SDRAM_READ_DELAY)
    ) u_core (
        .clk         (clk_sys),
        .rst         (rst_sys),
        .clk_pix     (clk_pix),
        .rst_pix     (rst_pix),
        .uart_rxd    (ftdi_txd),
        .uart_txd    (ftdi_rxd),
        .ft_clk      (ft_clk),
        .ft_data_in  (ft_data_in),
        .ft_data_out (ft_data_out),
        .ft_data_oe  (ft_data_oe),
        .ft_rxf_n    (ft_rxf_n_in),
        .ft_txe_n    (ft_txe_n_in),
        .ft_rd_n     (ft_rd_n),
        .ft_wr_n     (ft_wr_n),
        .ft_oe_n     (ft_oe_n),
        .buttons     (btn),
        .led_value   (led),         // the pattern the PC wrote to the LED register, dark after reset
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
endmodule
