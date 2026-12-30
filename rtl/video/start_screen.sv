// The start screen: after a reset this writes a picture into the memory from
// address 0 on, where the framebuffer is then, and says when it is there. So
// the monitor has a picture before any program has sent something, and it is an
// ordinary framebuffer: the first thing that is drawn goes over it.
//
// What is on it is in sim/models/start_screen.py, pixel for pixel: a dotted
// line along the four sides, the project's name in letters of 8 by 8 cells of
// 4 by 4 pixels, and a bar in seven sections under it. It is worked out, not
// stored: 76,800 words would be 75 block RAMs.
//
// A pixel in every clock in which the memory takes one: about a millisecond.
// `out_valid` is high without a gap from the third clock after the reset until the
// last word is taken. The user of this module needs that: see rtl/vgafpga_core.sv.
//
//   1   where the pixel is in the letters and in the bar
//   2   its colour
module start_screen #(
    parameter int unsigned AW = 24
) (
    input  logic          clk,
    input  logic          rst,        // synchronous, active high

    output logic          busy,       // from the reset until the last word has been taken
    output logic          done,       // one clock, then

    output logic          out_valid,
    input  logic          out_ready,
    output logic [AW-1:0] out_addr,
    output logic [15:0]   out_data    // RGB565
);
    localparam int unsigned WIDTH  = 320;
    localparam int unsigned HEIGHT = 240;
    localparam int unsigned LEFT   = 48;      // the first letter's left side; the rows are in the text below

    // A letter's row of 8 cells, the leftmost in bit 7.
    function automatic logic [7:0] cells(input logic [2:0] letter, input logic [2:0] row);
        logic [63:0] rows;
        unique case (letter)
            3'd0:       rows = 64'h00_00_66_66_66_3C_18_00;    // v
            3'd1, 3'd5: rows = 64'h00_00_3E_66_66_3E_06_3C;    // g
            3'd2, 3'd6: rows = 64'h00_00_3C_06_3E_66_3E_00;    // a
            3'd3:       rows = 64'h00_1E_30_7E_30_30_30_00;    // f
            3'd4:       rows = 64'h00_00_7C_66_66_7C_60_60;    // p
            default:    rows = '0;
        endcase
        return rows[{~row, 3'b111} -: 8];
    endfunction

    // A section's colour: green, red, blue, as a ZX Spectrum numbers them.
    function automatic logic [2:0] section(input logic [2:0] n);
        unique case (n)
            3'd0:    return 3'b010;    // red
            3'd1:    return 3'b110;    // yellow
            3'd2:    return 3'b100;    // green
            3'd3:    return 3'b101;    // cyan
            3'd4:    return 3'b001;    // blue
            3'd5:    return 3'b011;    // magenta
            default: return 3'b111;    // white
        endcase
    endfunction

    logic [8:0]    x;
    logic [7:0]    y;
    logic [AW-1:0] at;
    logic          more;       // x, y is a pixel that is still to be written

    logic          valid_1, last_1, dot_1, text_1, bar_1;
    logic [AW-1:0] at_1;
    logic [2:0]    letter_1, across_1;  // which letter, and which of its cells across
    logic [2:0]    part_1;     // which section of the bar,
    logic [1:0]    shade_1;    //   and which of its four steps
    logic [3:0]    row_1;      // half the row of the letters: 0 .. 15
    logic          last_2;

    wire step  = !out_valid || out_ready;
    wire right = (x == 9'(WIDTH - 1));
    wire below = (y == 8'(HEIGHT - 1));

    // Every second pixel, from each corner on; the sides are of even length, so the other half has the odd ones.
    wire dot_across = (y == '0 || below) && (x[0] == (x >= 9'(WIDTH / 2)));
    wire dot_down   = (x == '0 || right) && (y[0] == (y >= 8'(HEIGHT / 2)));

    // From the first letter's left side on, and the same along the bar: 0 to 223, or beyond.
    /* verilator lint_off UNUSEDSIGNAL */
    wire [8:0] in_text = x - 9'(LEFT);
    wire [8:0] in_bar  = x - 9'(LEFT + 3) + 9'(y[2:0]);      // slanted: a row further down is a pixel further left
    /* verilator lint_on UNUSEDSIGNAL */

    wire [7:0] cells_1  = cells(letter_1, row_1[3:1]);
    wire [2:0] colour_1 = section(part_1);
    // 13, 19, 25, 31. (Not "times 6": yosys takes one of the chip's multipliers for that.)
    wire [4:0] level_1  = 5'd13 + {1'b0, shade_1, 2'b00} + {2'b00, shade_1, 1'b0};

    always_ff @(posedge clk) begin
        done <= 1'b0;
        if (rst) begin
            x         <= '0;
            y         <= '0;
            at        <= '0;
            more      <= 1'b1;
            busy      <= 1'b1;
            valid_1   <= 1'b0;
            out_valid <= 1'b0;
        end else begin
            if (step) begin
                if (more) begin
                    x  <= right ? '0 : x + 9'd1;
                    at <= at + 1'b1;
                    if (right) y <= y + 8'd1;
                    if (right && below) more <= 1'b0;
                end
                valid_1   <= more;
                out_valid <= valid_1;
            end
            if (out_valid && out_ready && last_2) begin
                busy <= 1'b0;
                done <= 1'b1;
            end
        end

        if (step) begin
            last_1    <= right && below;
            at_1      <= at;
            dot_1     <= dot_across || dot_down;
            text_1    <= (y[7:5] == 3'd3) && (in_text < 9'd224);     // rows 96 to 127
            bar_1     <= (y[7:3] == 5'd17) && (in_bar < 9'd224);     // rows 136 to 143
            {letter_1, across_1} <= in_text[7:2];
            {part_1, shade_1}    <= in_bar[7:3];
            row_1     <= y[4:1];

            last_2   <= last_1;
            out_addr <= at_1;
            if (dot_1)                 out_data <= {5'd15, 6'd31, 5'd15};
            else if (text_1 && cells_1[~across_1]) out_data <= {1'b1, ~row_1, 2'b11, ~row_1, 5'd31};      // 31 and 63 less half the row; 31
            else if (bar_1)            out_data <= {{5{colour_1[1]}} & level_1, {6{colour_1[2]}} & {level_1, level_1[4]}, {5{colour_1[0]}} & level_1};
            else                       out_data <= '0;
        end
    end
endmodule
