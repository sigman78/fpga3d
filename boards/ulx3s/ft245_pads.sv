// The FT232H link's pins on the ULX3S: the three-state data pins and the delay
// cells on the inputs. The registers in the pin cells are in
// rtl/host/ft245_bus.sv. docs/ft232h-link.md, "Timing", has the arithmetic.
//
// Why the delay. The FT232H promises only that its outputs do not change
// before its clock edge (hold 0). The clock takes about 3 ns to get from its
// pin through the clock network to the input registers, so the byte after may
// already be on the pins when the registers look: the ECP5 datasheet wants
// data held 3.3 ns after the clock's edge at the pin, at this speed grade. A
// delay in the data's way moves that back towards 0, and there is plenty of
// time on the other side (7.7 ns).
//
// That was the plan; the board chose the number. With the FT232H's data
// outputs at 4 mA and slow edges, 0, 32, 64 and 96 steps read every byte right
// and 127 does not (55 aa 55 aa ... wrong in most blocks): slow edges arrive
// late, and hold for longer. 32 is well inside.
//
// The delay is DELAY steps of about 25 ps, 127 at most (3.2 ns). It is given
// as a number because nextpnr takes the datasheet's mode for this,
// SCLK_ZEROHOLD, without a word and sets a delay of 0.
module ft245_pads #(
    parameter int unsigned DELAY = 32
) (
    // pins
    inout  wire  [7:0] ft_data,
    input  logic       ft_rxf_n,
    input  logic       ft_txe_n,

    // to and from ft245_bus
    output logic [7:0] data_in,
    input  logic [7:0] data_out,
    input  logic       data_oe,
    output logic       rxf_n,
    output logic       txe_n
);
    assign ft_data = data_oe ? data_out : 8'bz;

    wire [9:0] from_pin = {ft_txe_n, ft_rxf_n, ft_data};
    wire [9:0] delayed;
    assign {txe_n, rxf_n, data_in} = delayed;

    for (genvar i = 0; i < 10; i++) begin : g_delay
        DELAYG #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE(DELAY)) u_delay (.A(from_pin[i]), .Z(delayed[i]));
    end
endmodule
