// Simulation top for test_core.py: the whole board-independent system
// (rtl/vgafpga_core.sv) with the SDRAM model behind the same register stages
// as boards/ulx3s/sdram_pads.sv puts between the controller and the pins:
// two on the way out, one on the way in, and the data pins driven a clock
// early. The pins themselves are ideal here (no delay), so the read delay is
// 2 + CAS latency + 1; on the board the pin delays add one more clock.
//
// `fault_stuck0` forces chosen data lines to 0 on the way back from the chip,
// like a broken trace, so that the self-test has something to find.
//
// The FT232H link is wired to the model of the FT232H, with the PC behind it
// as in tb_ft245.sv.
module tb_core #(
    parameter int unsigned CLK_HZ      = 100_000_000,
    parameter int unsigned UART_BAUD   = 3_000_000,  // 33 clocks a bit: 1 % faster than the PC end of the test
    parameter int unsigned CAS_LATENCY = 2,
    parameter int unsigned FT_RX_DEPTH = 64,         // small, so that it fills
    parameter bit          START_SCREEN = 1'b0       // most tests begin with the memory free and the test pattern on the screen
) (
    input  logic        clk,
    input  logic        rst,
    input  logic        clk_pix,
    input  logic        rst_pix,

    input  logic        uart_rxd,
    output logic        uart_txd,
    // the PC behind the FT232H, see sim/models/ft232h_model.sv
    input  logic        run,
    output logic        clkout,
    input  logic [7:0]  pc_out_data,
    input  logic        pc_out_valid,
    output logic        pc_out_ready,
    output logic [7:0]  pc_in_data,
    output logic        pc_in_valid,
    input  logic        pc_in_ready,
    input  logic [7:0]  gap_rx,
    input  logic [7:0]  gap_tx,
    output int unsigned ft_errors,

    input  logic [6:0]  buttons,
    output logic [7:0]  led_value,

    output logic [7:0]  video_r,
    output logic [7:0]  video_g,
    output logic [7:0]  video_b,
    output logic        video_de,
    output logic        video_hsync,
    output logic        video_vsync,

    input  logic [15:0] fault_stuck0,
    output int unsigned model_errors
);
    logic        sdram_csn, sdram_rasn, sdram_casn, sdram_wen;
    logic [1:0]  sdram_ba, sdram_dqm;
    logic [12:0] sdram_a;
    logic [15:0] sdram_dq_out, sdram_dq_in;
    logic        sdram_dq_oe;

    logic       ft_clk, ft_data_oe, ft_rxf_n, ft_txe_n, ft_rd_n, ft_wr_n, ft_oe_n;
    logic [7:0] ft_data_in, ft_data_out;
    logic       pin_rxf_n, pin_txe_n, pin_rd_n, pin_wr_n, pin_oe_n, pin_fpga_oe, pin_data_oe;
    logic [7:0] pin_data, pin_fpga_data;
    int unsigned reads, writes, refused;
    wire        _unused_ft = &{1'b0, pin_data_oe, reads, writes, refused};

    ft_wires u_wires (.*);

    ft232h_model u_ft232h (
        .run, .clkout,
        .data_o(pin_data), .data_o_oe(pin_data_oe), .data_i(pin_fpga_data), .data_i_oe(pin_fpga_oe),
        .rxf_n(pin_rxf_n), .txe_n(pin_txe_n), .rd_n(pin_rd_n), .wr_n(pin_wr_n), .oe_n(pin_oe_n),
        .pc_out_data, .pc_out_valid, .pc_out_ready, .pc_in_data, .pc_in_valid, .pc_in_ready,
        .gap_rx, .gap_tx, .errors(ft_errors), .reads, .writes, .refused
    );

    vgafpga_core #(
        .CLK_HZ           (CLK_HZ),
        .UART_BAUD        (UART_BAUD),
        .HOST_FIFO_DEPTH  (64),
        .FT_FIFO_DEPTH    (64),
        .FT_RX_DEPTH      (FT_RX_DEPTH),
        .START_SCREEN     (START_SCREEN),
        .SDRAM_CAS_LATENCY(CAS_LATENCY),
        .SDRAM_READ_DELAY (CAS_LATENCY + 3)
    ) u_core (.*);

    // ---- the pin registers, as in sdram_pads.sv -------------------------------
    /* verilator lint_off PROCASSINIT */
    logic [3:0]  cmd_q = 4'b0111, cmd_pad = 4'b0111;
    /* verilator lint_on PROCASSINIT */
    logic [1:0]  ba_q, ba_pad, dqm_q, dqm_pad;
    logic [12:0] a_q, a_pad;
    logic [15:0] dq_out_q, dq_out_pad, dq_pin;
    logic        oe_q, oe_pad;

    always_ff @(posedge clk) begin
        cmd_q    <= {sdram_csn, sdram_rasn, sdram_casn, sdram_wen};
        ba_q     <= sdram_ba;
        a_q      <= sdram_a;
        dqm_q    <= sdram_dqm;
        dq_out_q <= sdram_dq_out;
        oe_q     <= sdram_dq_oe;

        cmd_pad    <= cmd_q;
        ba_pad     <= ba_q;
        a_pad      <= a_q;
        dqm_pad    <= dqm_q;
        dq_out_pad <= dq_out_q;
        oe_pad     <= sdram_dq_oe || oe_q;

        sdram_dq_in <= dq_pin & ~fault_stuck0;
    end

    // Refresh rule scaled as in tb_sdram.sv: 32 refreshes in 250 us.
    /* verilator lint_off PINCONNECTEMPTY */
    sdram_model #(.REF_WINDOW(32), .T_REF_NS(250_000.0)) u_sdram (
        .clk      (~clk),
        .power_off(rst),
        .cke      (1'b1),
        .csn      (cmd_pad[3]),
        .rasn     (cmd_pad[2]),
        .casn     (cmd_pad[1]),
        .wen      (cmd_pad[0]),
        .ba       (ba_pad),
        .a        (a_pad),
        .dqm      (dqm_pad),
        .dq_i     (dq_out_pad),
        .dq_i_oe  (oe_pad),
        .dq_o     (dq_pin),
        .dq_o_oe  (),
        .errors   (model_errors)
    );
    /* verilator lint_on PINCONNECTEMPTY */
endmodule
