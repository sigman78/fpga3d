// ULX3S board wrapper: pads, clocks and reset only. Portable logic lives in rtl/.
// Port names must match boards/ulx3s/ulx3s_v20.lpf.
module top_ulx3s (
    input  logic       clk_25mhz,
    input  logic [6:0] btn,        // btn[0] = PWR (active low), btn[6:1] active high
    output logic [7:0] led,
    output logic       wifi_gpio0
);
    // Held high so the on-board ESP32 boots normally (see docs/board/ulx3s-manual.md).
    assign wifi_gpio0 = 1'b1;

    // Reset: asserted for two clocks after configuration, then follows FIRE1
    // (btn[1]) through a two-flop synchroniser. The initial value is the FPGA
    // power-on state of the flops, which Verilator's lint flags by default.
    /* verilator lint_off PROCASSINIT */
    logic [1:0] rst_sync = 2'b11;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge clk_25mhz) rst_sync <= {rst_sync[0], btn[1]};
    wire rst = rst_sync[1];

    blinky u_blinky (
        .clk(clk_25mhz),
        .rst(rst),
        .led(led)
    );

    // Buttons not used yet; referencing them keeps lint quiet.
    wire _unused = &{1'b0, btn[6:2], btn[0]};
endmodule
