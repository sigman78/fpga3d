// Test design for the FT232H link: every byte the PC sends over it comes back
// (rtl/host/ft245_loop.sv). Built by `make loop`, not a part of the renderer.
// Port names must match boards/ulx3s/ulx3s_v20.lpf and boards/ulx3s/ft245.lpf.
//
// LED 0 blinks about once a second while the FT232H's clock runs, the others
// count megabytes from the PC. FIRE1 resets.
module top_ft245_loop #(
    parameter int unsigned SYS_DIV   = 6,          // system clock = 500 MHz / SYS_DIV
    parameter int unsigned UART_BAUD = 3_000_000,
    parameter int unsigned FT_DELAY  = 32,         // see ft245_pads.sv
    parameter int unsigned FT_READ_CLOCKS = 4      // see rtl/host/ft245_bus.sv
) (
    input  logic       clk_25mhz,
    input  logic [6:0] btn,
    output logic [7:0] led,
    input  logic       ftdi_txd,   // USB serial, named from the FTDI side: PC -> FPGA
    output logic       ftdi_rxd,
    output logic       wifi_gpio0,

    input  logic       ft_clk,     // 60 MHz from the FT232H, while its mode is on
    inout  wire  [7:0] ft_data,
    input  logic       ft_rxf_n,
    input  logic       ft_txe_n,
    output logic       ft_rd_n,
    output logic       ft_wr_n,
    output logic       ft_oe_n,
    output logic       ft_siwu_n
);
    assign wifi_gpio0 = 1'b1;  // the ESP32 boots normally
    assign ft_siwu_n  = 1'b1;  // "send immediately" is not used

    logic clk_sys, clk_shift, clk_pix, clk_sdram, pll_locked;
    pll_sys #(.SYS_DIV(SYS_DIV), .SDRAM_PHASE_DEG(0)) u_pll (
        .clk_25mhz, .clk_sys, .clk_shift, .clk_pix, .clk_sdram, .locked(pll_locked)
    );
    wire _unused = &{1'b0, clk_shift, clk_pix, clk_sdram, btn[6:2], btn[0]};

    logic rst;
    reset_sync u_rst (.clk(clk_sys), .arst(!pll_locked || btn[1]), .rst(rst));

    logic [7:0] data_in, data_out;
    logic       data_oe, rxf_n, txe_n;
    ft245_pads #(.DELAY(FT_DELAY)) u_pads (
        .ft_data, .ft_rxf_n, .ft_txe_n,
        .data_in, .data_out, .data_oe, .rxf_n, .txe_n
    );

    ft245_loop #(.CLK_HZ(500_000_000 / SYS_DIV), .UART_BAUD(UART_BAUD), .READ_CLOCKS(FT_READ_CLOCKS)) u_loop (
        .clk(clk_sys), .rst(rst),
        .uart_rxd(ftdi_txd), .uart_txd(ftdi_rxd), .led(led),
        .ft_clk(ft_clk),
        .ft_data_in(data_in), .ft_data_out(data_out), .ft_data_oe(data_oe),
        .ft_rxf_n(rxf_n), .ft_txe_n(txe_n),
        .ft_rd_n, .ft_wr_n, .ft_oe_n
    );
endmodule
