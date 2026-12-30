// The way between the FT232H's pins and the design's registers, for
// testbenches: pads, wires and the FPGA's clock network as delays, with the
// slow-corner figures of docs/ft232h-link.md ("Timing"). A design that is a
// clock out, or launches on the wrong edge, then fails the FT232H model's
// set-up check as it would fail on the board.
//
//   T_CLK_PS  CLKOUT at the FT232H to the clock at the pin registers: 0.6 ns of
//             wire, 3.3 in the FPGA
//   T_IN_PS   a pin of the FT232H to an input register: the wire, and the delay
//             cell (longer here than on the board: docs/ft232h-link.md)
//   T_OUT_PS  the clock at an output register to the FT232H's pin
//   T_DRIVE_PS  the same for the data pins' driver, whose register is not in the
//             pin cell
//
// Every change is carried over, however close two of them are.
module ft_wires #(
    parameter int unsigned T_CLK_PS   = 3900,
    parameter int unsigned T_IN_PS    = 3900,
    parameter int unsigned T_OUT_PS   = 4100,
    parameter int unsigned T_DRIVE_PS = 8000
) (
    // at the FT232H
    input  logic       clkout,
    input  logic [7:0] pin_data,
    input  logic       pin_rxf_n,
    input  logic       pin_txe_n,
    output logic [7:0] pin_fpga_data,
    output logic       pin_fpga_oe,
    output logic       pin_rd_n,
    output logic       pin_wr_n,
    output logic       pin_oe_n,
    // at the design
    output logic       ft_clk,
    output logic [7:0] ft_data_in,
    output logic       ft_rxf_n,
    output logic       ft_txe_n,
    input  logic [7:0] ft_data_out,
    input  logic       ft_data_oe,
    input  logic       ft_rd_n,
    input  logic       ft_wr_n,
    input  logic       ft_oe_n
);
    initial begin
        ft_clk = 1'b0;
        {pin_rd_n, pin_wr_n, pin_oe_n, pin_fpga_oe} = 4'b1110;
        {ft_rxf_n, ft_txe_n} = 2'b11;
    end

    always @(clkout)      ft_clk        <= #(T_CLK_PS * 1ps)   clkout;
    always @(pin_data)    ft_data_in    <= #(T_IN_PS * 1ps)    pin_data;
    always @(pin_rxf_n)   ft_rxf_n      <= #(T_IN_PS * 1ps)    pin_rxf_n;
    always @(pin_txe_n)   ft_txe_n      <= #(T_IN_PS * 1ps)    pin_txe_n;
    always @(ft_data_out) pin_fpga_data <= #(T_OUT_PS * 1ps)   ft_data_out;
    always @(ft_data_oe)  pin_fpga_oe   <= #(T_DRIVE_PS * 1ps) ft_data_oe;
    always @(ft_rd_n)     pin_rd_n      <= #(T_OUT_PS * 1ps)   ft_rd_n;
    always @(ft_wr_n)     pin_wr_n      <= #(T_OUT_PS * 1ps)   ft_wr_n;
    always @(ft_oe_n)     pin_oe_n      <= #(T_OUT_PS * 1ps)   ft_oe_n;
endmodule
