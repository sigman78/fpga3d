// Test pattern: eight colour bars over the top two thirds of the picture, four
// sawtooth ramps (red, green, blue, grey) below, and a one-pixel white frame
// around the edge. The frame shows at a glance whether the first and last row
// and column reach the screen; the ramps exercise every 8-bit colour value.
//
// Purely combinational: r, g, b are valid in the same clock as x, y and de,
// so the sync signals need no delay to stay aligned with the pixels.
module test_pattern #(
    parameter int unsigned H_ACTIVE = 640,
    parameter int unsigned V_ACTIVE = 480,
    parameter int unsigned XW       = 10,
    parameter int unsigned YW       = 10
) (
    input  logic [XW-1:0] x,
    input  logic [YW-1:0] y,
    input  logic          de,
    output logic [7:0]    r,
    output logic [7:0]    g,
    output logic [7:0]    b
);
    localparam int unsigned BAR_W  = H_ACTIVE / 8;             // width of one bar
    localparam int unsigned RAMP_Y = V_ACTIVE * 2 / 3;         // first ramp row
    localparam int unsigned RAMP_H = (V_ACTIVE - RAMP_Y) / 4;  // rows per ramp

    logic [2:0] bar;    // colour bar that x falls in, 0 = leftmost
    logic [1:0] strip;  // ramp strip that y falls in, 0 = topmost
    logic       border;
    logic [7:0] ramp;

    always_comb begin
        // A loop in always_comb is unrolled into parallel hardware: seven
        // comparators here, with the last assignment that fires winning.
        bar = 3'd0;
        for (int unsigned i = 1; i < 8; i++) begin
            if (x >= XW'(i * BAR_W)) bar = 3'(i);
        end

        strip = 2'd0;
        for (int unsigned i = 1; i < 4; i++) begin
            if (y >= YW'(RAMP_Y + i * RAMP_H)) strip = 2'(i);
        end

        border = (x == '0) || (x == XW'(H_ACTIVE - 1))
              || (y == '0) || (y == YW'(V_ACTIVE - 1));
        ramp   = x[7:0];
    end

    always_comb begin
        {r, g, b} = 24'h000000;  // black outside the picture and by default
        if (de) begin
            if (border) begin
                {r, g, b} = 24'hFFFFFF;
            end else if (y < YW'(RAMP_Y)) begin
                // white, yellow, cyan, green, magenta, red, blue, black
                g = {8{~bar[2]}};
                r = {8{~bar[1]}};
                b = {8{~bar[0]}};
            end else begin
                unique case (strip)
                    2'd0: r = ramp;
                    2'd1: g = ramp;
                    2'd2: b = ramp;
                    2'd3: {r, g, b} = {3{ramp}};
                endcase
            end
        end
    end
endmodule
