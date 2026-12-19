// Free-running counter with its top 8 bits on the LEDs.
// Phase 0 placeholder: small enough to read at a glance, but it goes through
// every flow (lint, synth, place-and-route, Verilator, cocotb, formal).
module blinky #(
    parameter int unsigned WIDTH = 28  // 2^28 / 25 MHz = 10.7 s per full LED cycle
) (
    input  logic       clk,
    input  logic       rst,  // synchronous, active high
    output logic [7:0] led
);
    logic [WIDTH-1:0] count;

    always_ff @(posedge clk) begin
        if (rst) count <= '0;
        else     count <= count + 1'b1;
    end

    assign led = count[WIDTH-1-:8];

`ifdef FORMAL
    // $past() is meaningless on the first clock, so gate every check on this.
    /* verilator lint_off PROCASSINIT */
    logic f_past_valid = 1'b0;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge clk) f_past_valid <= 1'b1;

    always_ff @(posedge clk) begin
        // The solver starts from an arbitrary state unless told otherwise:
        // require reset on the first clock so traces begin from count == 0.
        if (!f_past_valid) assume (rst);
        if (f_past_valid && $past(rst))  assert (count == '0);
        if (f_past_valid && !$past(rst)) assert (count == $past(count) + 1'b1);
        // Reachability: the solver must find a trace that lights two LEDs.
        // Gated like the asserts, or the arbitrary pre-reset state satisfies it.
        cover (f_past_valid && led == 8'h03);
    end
`endif
endmodule
