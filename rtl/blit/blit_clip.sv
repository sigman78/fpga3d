// One axis of the 2D accelerator's clipping.
//
// `len` pixels starting at `pos` are wanted; the surface has pixels
// 0 .. limit-1. What is left of the run inside the surface starts at `first`
// and is `count` pixels long, or there is nothing left (`empty`).
//
// For a copy, `src` is the source coordinate that goes with `pos`, and
// `src_first` the one that goes with `first`: cutting pixels off the start of
// the destination run moves the start of the source run by as many.
//
//        pos                    pos+len
//         |<-------- len -------->|
//   ------+-----+-----------------+----------+------
//               0                          limit
//               |<----- count --->|
//             first
//
// The work is spread over three clocks, each with one addition or comparison
// between flip-flops, to fit a 10 ns clock: the outputs are right from the
// third clock edge after the inputs last changed, and stay right while the
// inputs stay.
//
// The proof in formal/blit_clip_check.sv states the result pixel by pixel:
// any pixel is in the run that comes out exactly if it was wanted and is
// inside the surface.
module blit_clip (
    input  logic               clk,

    input  logic signed [17:0] pos,
    input  logic [15:0]        len,
    input  logic [10:0]        limit,     // at most 1024
    input  logic [15:0]        src,

    output logic               empty,
    output logic [9:0]         first,
    output logic [10:0]        count,
    output logic [15:0]        src_first
);
    // Clock 1: where the run stops, and its start moved up to pixel 0.
    logic signed [18:0] stop;         // one past the last pixel wanted; cannot overflow
    logic [16:0]        low;
    logic [15:0]        src_low;

    // Clock 2: its end moved down to the limit.
    logic               ends_early;   // it ends at or before pixel 0
    logic [10:0]        high;         // meaningful unless ends_early
    logic [16:0]        low_2;
    logic [15:0]        src_low_2;

    always_ff @(posedge clk) begin
        stop    <= 19'(pos) + $signed({3'b000, len});
        low     <= pos[17] ? 17'd0 : pos[16:0];
        src_low <= pos[17] ? src - pos[15:0] : src;      // src + (0 - pos)

        ends_early <= (stop <= 19'sd0);
        high       <= (stop > $signed({8'd0, limit})) ? limit : stop[10:0];
        low_2      <= low;
        src_low_2  <= src_low;

        // Clock 3: what is left between the two.
        empty     <= ends_early || (low_2 >= {6'd0, high});
        first     <= low_2[9:0];
        count     <= high - low_2[10:0];
        src_first <= src_low_2;
    end

    // What the user promises (rtl/common/promise.sv: assumed in the proof,
    // checked in simulation, not in the hardware). There is no reset here.
    promise limit_at_most_1024 (.clk, .rst(1'b0), .kept(limit <= 11'd1024));
endmodule
