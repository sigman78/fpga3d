// ULX3S SDRAM pads: the clock output and the bidirectional data pins. The
// command and address pins need nothing special and are wired in the top level.
module sdram_pads (
    input  logic        clk,
    output logic        sdram_clk,
    inout  wire  [15:0] sdram_d,
    input  logic [15:0] dq_out,
    input  logic        dq_oe,      // 1: drive dq_out onto the pins
    output logic [15:0] dq_in
);
    // The SDRAM clock is the inverse of ours: its rising edge falls in the
    // middle of our clock period. Our outputs change at our rising edge, so the
    // chip samples them half a period later, well clear of the change; and data
    // the chip launches at its rising edge has half a period to reach us. At
    // 25 MHz that is 20 ns either way against a few ns of real delay.
    //
    // A clock leaves the FPGA cleanly through a double-data-rate output cell fed
    // with constants (0 after our rising edge, 1 after our falling edge), rather
    // than by routing the clock net itself to a pin.
    ODDRX1F u_clk (
        .SCLK(clk),
        .RST (1'b0),
        .D0  (1'b0),
        .D1  (1'b1),
        .Q   (sdram_clk)
    );

    // Bidirectional data pins: driven while dq_oe is high, otherwise released
    // (high impedance, 'z) so the chip can drive them; dq_in always reads the
    // pins. The tools turn this pattern into the FPGA's bidirectional pad cells.
    assign sdram_d = dq_oe ? dq_out : 16'bz;
    assign dq_in   = sdram_d;
endmodule
