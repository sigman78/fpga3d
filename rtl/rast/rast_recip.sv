// A reciprocal for every clock: r = 2**31 / d, rounded down, for a 16-bit
// d whose top bit is set (32768 .. 65535). So r is 32768 .. 65536.
//
// It is long division as on paper, in binary, one digit of the result per
// clock, and since the pipeline is as long as the result has digits, a new
// division can start in every clock while the earlier ones are on their way.
//
// Each stage has the digits so far (`quot`) and what is left to divide
// (`rem`), always less than d. The next digit: bring down the next digit of
// 2**31, which is a 0, so what is left doubles; if d goes into that, the
// digit is 1 and d is taken off, else the digit is 0. In symbols, with i the
// number of the stage:
//
//     quot * d + rem = 2**(15 + i)      and      rem < d
//
// The first stage has the result's two top digits at once. 2**16 / d is 2
// with nothing left for d = 32768, and 1 with 2**16 - d left for any other
// d. After 15 more stages the line above reads quot * d + rem = 2**31: quot
// is the result.
//
// Only d's lower 15 bits are passed in, as its top bit is always 1.
// The result comes 16 clocks after them.
module rast_recip (
    input  logic        clk,

    input  logic [14:0] mantissa,   // d is {1, mantissa}
    output logic [16:0] r           // 16 clocks later
);
    localparam int unsigned STAGES = 16;

    logic [15:0] d    [1:STAGES];
    logic [15:0] rem  [1:STAGES];
    logic [16:0] quot [1:STAGES];
    logic        fits [2:STAGES];   // d goes into twice what the stage before has left: the digit is 1

    for (genvar i = 1; i <= STAGES; i++) begin : g_stage
        if (i == 1) begin : g_first
            wire [15:0] d_in = {1'b1, mantissa};

            always_ff @(posedge clk) begin
                d[1]    <= d_in;
                quot[1] <= (mantissa == '0) ? 17'd2 : 17'd1;
                rem[1]  <= (mantissa == '0) ? 16'd0 : -d_in;   // 2**16 - d
            end
        end else begin : g_digit
            // Twice what is left, less d: between -d and d, so 17 bits
            // hold it with its sign.
            wire [16:0] over = {rem[i-1], 1'b0} - {1'b0, d[i-1]};

            assign fits[i] = !over[16];                                    // it is not negative

            always_ff @(posedge clk) begin
                d[i]    <= d[i-1];
                quot[i] <= {quot[i-1][15:0], fits[i]};
                rem[i]  <= fits[i] ? over[15:0] : {rem[i-1][14:0], 1'b0};
            end
        end
    end

    assign r = quot[STAGES];

`ifdef FORMAL
    // What is proved, for a new d in every clock:
    //
    //   1. In every stage, rem < d and quot * d + rem = 2**(15 + i).
    //   2. So at the output, r * d + rem = 2**31 with rem < d, which is
    //      what "2**31 / d, rounded down" means: there is only one such r.
    //
    // quot * d is not written as a multiplication in 1: the proof keeps a
    // product of its own next to each stage, built up the way the quotient
    // is (doubled, plus d when the new digit is 1). Statement 2 then does
    // use the multiplier: the output times d is that product.
    //
    // The pipeline has no reset, so it starts with anything in it: f_known
    // says which stages hold a division that was started properly. Nothing
    // in the pipeline depends on anything older than 16 clocks, so looking
    // at 17 clocks in a row (the proof's depth) sees all there is to see.
    /* verilator lint_off PROCASSINIT */
    logic [STAGES:1] f_known = '0;
    /* verilator lint_on PROCASSINIT */
    logic [32:0]     f_prod [1:STAGES];

    always_ff @(posedge clk) begin
        f_known   <= {f_known[STAGES-1:1], 1'b1};
        f_prod[1] <= (mantissa == '0) ? 33'h1_0000 : 33'({1'b1, mantissa});
        for (int i = 2; i <= STAGES; i++)
            f_prod[i] <= {f_prod[i-1][31:0], 1'b0} + (fits[i] ? 33'(d[i-1]) : 33'd0);
    end

    always_ff @(posedge clk) begin
        for (int i = 1; i <= STAGES; i++) begin
            if (f_known[i]) begin
                assert (d[i][15]);
                assert (rem[i] < d[i]);                                             // 1
                assert (f_prod[i] + 33'(rem[i]) == 33'd1 << (15 + i));
            end
        end
        if (f_known[STAGES]) begin
            assert (33'(r) * 33'(d[STAGES]) == f_prod[STAGES]);                     // 2
            assert (r >= 17'd32768 && r <= 17'd65536);
        end

        cover (f_known[STAGES] && r == 17'd65536);
        cover (f_known[STAGES] && r == 17'd32768);
        // As much left over as there can be. (Not d - 1: then d would go
        // into 2**31 + 1, which is 3 times a prime too large to be d.)
        cover (f_known[STAGES] && rem[STAGES] == d[STAGES] - 16'd2);
    end
`endif
endmodule
