// A value, DELAY clocks later: what `in` is in one clock, `out` is DELAY
// clocks after it. The same as DELAY registers in a row, for values that are
// many bits wide and wait long: those would be WIDTH * DELAY flip-flops, and
// this is a small memory and a counter.
//
// How. The memory is written in every clock, at the counter's place, and
// read at the place written DELAY - 1 clocks ago; the memory takes one clock
// more to give what is there. It has room for DELAY values or more (the next
// power of two), so the place read is never the one being written.
//
// No reset and no "valid": the line never stops and carries whatever it is
// given. After power-on, `out` is anything for the first DELAY clocks; who
// uses it knows which clocks count (the rasteriser keeps a pixel's "there
// is one" bit in flip-flops beside this).
module delay_line #(
    parameter int unsigned WIDTH = 16,
    parameter int unsigned DELAY = 22,    // clocks from `in` to `out`: at least 2

    localparam int unsigned AW = $clog2(DELAY)
) (
    input  logic             clk,
    input  logic [WIDTH-1:0] in,
    output logic [WIDTH-1:0] out
);
    if (DELAY < 2) begin : g_check
        $error("delay_line: DELAY must be at least 2");
    end

    /* verilator lint_off PROCASSINIT */
    logic [AW-1:0] place = '0;   // where the value of this clock goes; any start will do
    /* verilator lint_on PROCASSINIT */

    always_ff @(posedge clk) place <= place + AW'(1);

    ram_dual_clock #(.WIDTH(WIDTH), .DEPTH(2**AW)) u_values (
        .wr_clk (clk),
        .wr_en  (1'b1),
        .wr_addr(place),
        .wr_data(in),
        .rd_clk (clk),
        .rd_addr(place - AW'(DELAY - 1)),
        .rd_data(out)
    );

`ifdef FORMAL
    // The proof keeps the last DELAY values of `in` in registers in a row,
    // which is what this module stands for, and compares.
    logic [WIDTH-1:0]  f_row [DELAY];
    /* verilator lint_off PROCASSINIT */
    logic [AW:0]       f_clocks = '0;    // clocks so far, stops at DELAY
    /* verilator lint_on PROCASSINIT */

    always_ff @(posedge clk) begin
        f_row[0] <= in;
        for (int i = 1; i < DELAY; i++) f_row[i] <= f_row[i-1];
        if (f_clocks != (AW + 1)'(DELAY)) f_clocks <= f_clocks + (AW + 1)'(1);

        if (f_clocks == (AW + 1)'(DELAY)) assert (out == f_row[DELAY-1]);

        // Two different values in the line at once, and both come out.
        cover (f_clocks == (AW + 1)'(DELAY) && out != $past(out) && out != in);
    end
`endif
endmodule
