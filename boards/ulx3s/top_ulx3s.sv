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

    // ---- host port: the PC reads and writes registers over the USB serial link --
    // Runs on the 25 MHz clock for now. See rtl/host/host_bridge.sv for the
    // command format and sw/host/hostlink.py for the PC side.
    logic        bus_valid, bus_write, bus_ready;
    logic [15:0] bus_addr;
    logic [31:0] bus_wdata, bus_rdata;
    logic        rx_overflow;

    host_uart #(.CLK_HZ(25_000_000), .BAUD(UART_BAUD)) u_host (
        .clk        (clk_pix),
        .rst        (rst_pix),
        .rxd        (ftdi_txd),
        .txd        (ftdi_rxd),
        .bus_valid  (bus_valid),
        .bus_write  (bus_write),
        .bus_addr   (bus_addr),
        .bus_wdata  (bus_wdata),
        .bus_ready  (bus_ready),
        .bus_rdata  (bus_rdata),
        .rx_overflow(rx_overflow)
    );

    // Buttons are pressed at any moment, so they pass through two flops before
    // anything on clk_pix looks at them.
    logic [6:0] btn_meta, btn_sync;
    always_ff @(posedge clk_pix) begin
        btn_meta <= btn;
        btn_sync <= btn_meta;
    end

    logic [7:0] led_value, led_count;
    logic       led_override;

    // The top byte of the bus address picks the target: 0x00.. system
    // registers, 0x01.. memory access. Anything else reads as zero.
    wire         sel_sys = (bus_addr[15:8] == 8'h00);
    wire         sel_mem = (bus_addr[15:8] == 8'h01);
    logic        sys_ready, mem_ready;
    logic [31:0] sys_rdata, mem_rdata;

    assign bus_ready = sel_sys ? sys_ready : sel_mem ? mem_ready : 1'b1;
    assign bus_rdata = sel_sys ? sys_rdata : sel_mem ? mem_rdata : '0;

    sys_regs u_sys_regs (
        .clk         (clk_pix),
        .rst         (rst_pix),
        .bus_valid   (bus_valid && sel_sys),
        .bus_write   (bus_write),
        .bus_addr    (bus_addr),
        .bus_wdata   (bus_wdata),
        .bus_ready   (sys_ready),
        .bus_rdata   (sys_rdata),
        .buttons     (btn_sync),
        .frame_tick  (x == '0 && y == '0),
        .rx_overflow (rx_overflow),
        .led_value   (led_value),
        .led_override(led_override)
    );

    // ---- SDRAM: controller, pads, and word-at-a-time access for the PC ---------
    logic        mem_req_valid, mem_req_ready, mem_req_write, mem_rsp_valid, mem_init_done;
    logic [23:0] mem_req_addr;
    logic [15:0] mem_req_wdata, mem_rsp_rdata;
    logic [15:0] sdram_dq_out, sdram_dq_in;
    logic        sdram_dq_oe;

    mem_regs u_mem_regs (
        .clk      (clk_pix),
        .rst      (rst_pix),
        .bus_valid(bus_valid && sel_mem),
        .bus_write(bus_write),
        .bus_addr (bus_addr[7:0]),
        .bus_wdata(bus_wdata),
        .bus_ready(mem_ready),
        .bus_rdata(mem_rdata),
        .req_valid(mem_req_valid),
        .req_ready(mem_req_ready),
        .req_write(mem_req_write),
        .req_addr (mem_req_addr),
        .req_wdata(mem_req_wdata),
        .rsp_valid(mem_rsp_valid),
        .rsp_rdata(mem_rsp_rdata),
        .init_done(mem_init_done)
    );

    sdram_ctrl #(.CLK_HZ(25_000_000), .CAS_LATENCY(2)) u_sdram (
        .clk         (clk_pix),
        .rst         (rst_pix),
        .req_valid   (mem_req_valid),
        .req_ready   (mem_req_ready),
        .req_write   (mem_req_write),
        .req_addr    (mem_req_addr),
        .req_wdata   (mem_req_wdata),
        .rsp_valid   (mem_rsp_valid),
        .rsp_rdata   (mem_rsp_rdata),
        .init_done   (mem_init_done),
        .sdram_csn   (sdram_csn),
        .sdram_rasn  (sdram_rasn),
        .sdram_casn  (sdram_casn),
        .sdram_wen   (sdram_wen),
        .sdram_ba    (sdram_ba),
        .sdram_a     (sdram_a),
        .sdram_dqm   (sdram_dqm),
        .sdram_dq_out(sdram_dq_out),
        .sdram_dq_oe (sdram_dq_oe),
        .sdram_dq_in (sdram_dq_in)
    );

    assign sdram_cke = 1'b1;  // clock always enabled

    sdram_pads u_sdram_pads (
        .clk      (clk_pix),
        .sdram_clk(sdram_clk),
        .sdram_d  (sdram_d),
        .dq_out   (sdram_dq_out),
        .dq_oe    (sdram_dq_oe),
        .dq_in    (sdram_dq_in)
    );

    // ---- life sign: LEDs count on the pixel clock, unless the PC takes them over --
    blinky u_blinky (.clk(clk_pix), .rst(rst_pix), .led(led_count));
    assign led = led_override ? led_value : led_count;
endmodule
