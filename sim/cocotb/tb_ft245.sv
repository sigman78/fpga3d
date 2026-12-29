// Simulation top for test_ft245.py: the FT232H link (LOOP = 0: ft245_sync with
// its two byte streams free) or the whole loopback test design (LOOP = 1:
// ft245_loop with its UART), wired to the model of the FT232H.
module tb_ft245 #(
    parameter bit          LOOP       = 1'b0,
    parameter int unsigned FIFO_DEPTH = 64,
    parameter int unsigned READ_CLOCKS = 4,
    parameter int unsigned CLK_HZ     = 83_333_333,
    parameter int unsigned UART_BAUD  = 3_000_000
) (
    input  logic       clk,
    input  logic       arst,

    // LOOP = 0: the link's streams
    output logic [7:0] rx_data,
    output logic       rx_valid,
    input  logic       rx_ready,
    input  logic [7:0] tx_data,
    input  logic       tx_valid,
    output logic       tx_ready,

    // LOOP = 1
    input  logic       uart_rxd,
    output logic       uart_txd,
    output logic [7:0] led,

    // the PC behind the FT232H
    input  logic       run,
    output logic       clkout,
    input  logic [7:0] pc_out_data,
    input  logic       pc_out_valid,
    output logic       pc_out_ready,
    output logic [7:0] pc_in_data,
    output logic       pc_in_valid,
    input  logic       pc_in_ready,
    input  logic [7:0] gap_rx,
    input  logic [7:0] gap_tx,
    output int unsigned errors,
    output int unsigned reads,
    output int unsigned writes,
    output int unsigned refused
);
    logic       ft_clk, ft_data_oe, ft_rxf_n, ft_txe_n, ft_rd_n, ft_wr_n, ft_oe_n;
    logic [7:0] ft_data_in, ft_data_out;
    logic       pin_rxf_n, pin_txe_n, pin_rd_n, pin_wr_n, pin_oe_n, pin_fpga_oe, pin_data_oe;
    logic [7:0] pin_data, pin_fpga_data;
    wire        _unused_oe = &{1'b0, pin_data_oe};

    ft_wires u_wires (.*);

    ft232h_model u_ft232h (
        .run, .clkout,
        .data_o(pin_data), .data_o_oe(pin_data_oe), .data_i(pin_fpga_data), .data_i_oe(pin_fpga_oe),
        .rxf_n(pin_rxf_n), .txe_n(pin_txe_n), .rd_n(pin_rd_n), .wr_n(pin_wr_n), .oe_n(pin_oe_n),
        .pc_out_data, .pc_out_valid, .pc_out_ready, .pc_in_data, .pc_in_valid, .pc_in_ready,
        .gap_rx, .gap_tx, .errors, .reads, .writes, .refused
    );

    if (LOOP) begin : g_loop
        // The clock is counted for a tenth of a millisecond, not a hundredth of
        // a second: 60 MHz reads 750.
        ft245_loop #(
            .CLK_HZ(CLK_HZ), .UART_BAUD(UART_BAUD), .FIFO_DEPTH(FIFO_DEPTH), .READ_CLOCKS(READ_CLOCKS), .GATE_CLOCKS(CLK_HZ / 10_000)
        ) dut (.rst(arst), .*);
        assign {rx_data, rx_valid, tx_ready} = '0;
        wire _unused = &{1'b0, rx_ready, tx_data, tx_valid};
    end else begin : g_link
        ft245_sync #(.FIFO_DEPTH(FIFO_DEPTH), .READ_CLOCKS(READ_CLOCKS)) dut (.*);
        assign {uart_txd, led} = '0;
        wire _unused = &{1'b0, uart_rxd};
    end
endmodule
