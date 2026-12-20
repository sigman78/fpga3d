// Proof of rtl/blit/blit_clip.sv, stated pixel by pixel.
//
// `p` is any pixel coordinate at all. It is an input of this wrapper, and the
// solver is free in its choice of inputs, so what is asserted here holds for
// every pixel and every setting of the module's own inputs at once. (That
// extra input is why the proof sits in a wrapper and not in the module.)
//
// The module takes three clocks, so the statement is: whenever its inputs
// have been the same for the last three clocks, its outputs are right.
module blit_clip_check (
    input logic               clk,
    input logic signed [17:0] pos,
    input logic [15:0]        len,
    input logic [10:0]        limit,
    input logic [15:0]        src,
    input logic signed [19:0] p
);
    logic        empty;
    logic [9:0]  first;
    logic [10:0] count;
    logic [15:0] src_first;

    blit_clip u_clip (.*);

    // Clocks since the start, up to 3: $past(.., 3) means something from then on.
    /* verilator lint_off PROCASSINIT */
    logic [1:0] f_age = 2'd0;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge clk) if (f_age != 2'd3) f_age <= f_age + 2'd1;

    wire [60:0] f_in = {pos, len, limit, src};

    // The definition: asked for, and on the surface.
    wire wanted     = (p >= 20'(pos)) && (p < 20'(pos) + $signed({4'd0, len}));
    wire on_surface = (p >= 20'sd0) && (p < $signed({9'd0, limit}));
    // What the module's answer says about this pixel.
    wire given      = !empty && (p >= $signed({10'd0, first}))
                             && (p < $signed({10'd0, first}) + $signed({9'd0, count}));

    always_ff @(posedge clk) begin
        // (That limit is at most 1024 is the user's promise, in the module itself.)
        if (f_age == 2'd3 && f_in == $past(f_in) && f_in == $past(f_in, 2) && f_in == $past(f_in, 3)) begin
            assert (given == (wanted && on_surface));
            if (!empty) begin
                assert (count != 11'd0);
                // The source moves along with the destination.
                assert (src_first == src + 16'(18'({8'd0, first}) - pos));
            end

            cover (!empty && pos < 0 && 20'(pos) + $signed({4'd0, len}) > $signed({9'd0, limit}));  // cut at both ends
            cover (!empty && pos > 0 && count == len[10:0] && len < 16'd1024);                       // nothing cut
            cover (!empty && count == 11'd1024);
            cover (empty && len != 0 && pos > 0);   // wholly beyond the end
            cover (empty && len != 0 && pos < 0);   // wholly before the start
        end
    end
endmodule
