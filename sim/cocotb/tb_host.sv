// Simulation top for test_host_uart.py: the host port and the system registers
// wired together the same way boards/ulx3s/top_ulx3s.sv wires them.
module tb_host #(
    parameter int unsigned CLK_HZ         = 25_000_000,
    parameter int unsigned BAUD           = 1_000_000,
    parameter int unsigned FIFO_DEPTH     = 16,
    parameter int unsigned TIMEOUT_CLOCKS = 2000
) (
    input  logic       clk,
    input  logic       rst,
    input  logic       rxd,
    output logic       txd,
    input  logic [6:0] buttons,
    input  logic       frame_tick,
    output logic [7:0] led_value
);
    logic        bus_valid, bus_write, bus_ready;
    logic [15:0] bus_addr;
    logic [31:0] bus_wdata, bus_rdata;
    logic        rx_overflow;
    wire         ft_rx_byte = 1'b0, ft_tx_byte = 1'b0;

    host_uart #(
        .CLK_HZ(CLK_HZ), .BAUD(BAUD), .FIFO_DEPTH(FIFO_DEPTH), .TIMEOUT_CLOCKS(TIMEOUT_CLOCKS)
    ) u_host (.*);

    sys_regs u_sys_regs (.*);
endmodule
