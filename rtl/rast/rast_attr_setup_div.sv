// Attribute setup, a triangle's interpolants from its vertex attributes: for
// each attribute the six words of the rasteriser's list (its start value,
// its gradient per row, its gradient per pixel; 32 bits each, low half
// first).
//
// What comes out is defined by `attr_setup_words` in sim/models/raster_model.py,
// word for word; docs/attribute-setup.md says why it is these sums. In short,
// with a, b, c the vertices from top to bottom (sixteenths of a pixel), and
// va, vb, vc an attribute's values at them (a whole number of 1/65536):
//
//   across = (vb - va) * (c.y - a.y) - (vc - va) * (b.y - a.y)
//   down   = (vc - va) * (b.x - a.x) - (vb - va) * (c.x - a.x)
//            (both with the other sign if the direction's sum was below 0;
//            `area` is that sum without its sign)
//
//   per pixel = round(16 * across / area)
//   per row   = round(16 * down / area) + step * per pixel
//   start     = va + round((across * dx + down * dy) / area)
//               and half a unit (32768) more for depth and colour
//
// across / area is what the attribute changes by per sixteenth of a pixel to
// the right, down / area the same downwards. `step` is the whole pixels that
// the long edge moves per row; dx and dy are the way from vertex a to the
// centre of the first row's first pixel. Each of the three is kept as its
// low 32 bits: a quotient can be far larger, and the drawing counts on the
// words wrapping around as the PC's did.
//
// The attributes, in the order they are worked out, where the list has them
// at the vertices (top, middle, bottom) and where their six words go:
//
//   depth    words 19, 20, 21, a whole number each          to 19..24
//   blue     the low bytes of words 26, 28, 30              to 37..42
//   green    the low bytes of words 25, 27, 29              to 31..36
//   red      their high bytes                               to 25..30
//   S, T     words 43..48 and 49..54: 32 bits a vertex,
//            low half first, with a sign                    to the same places
//   Q        words 55..60, the same without a sign          to 55..60
//
// Colour with `shade`, S and T with `texture`, Q with `persp` too. An
// attribute's per-vertex words are all read before its six words are
// written, and red comes last of the colours, since its words go where the
// colours were.
//
// How. One attribute after another, one thing after another, as in edge
// setup (rtl/rast/rast_edge_setup.sv), which has run before this and gives
// the triangle: a multiplier of 50 by 18 bits, a divider of 68 by 32
// (rtl/common/div_serial.sv), one sum.
//
//   S_VALUE              where the attribute's per-vertex words are
//   S_GET, S_USE         a word from the list, three or six times: va, and
//                        vb - va and vc - va
//   S_MUL1..S_KEEP       two products added up; four jobs:
//                          across, down
//                          the step times "per pixel"     (one product)
//                          across * dx + down * dy + half the area
//   S_SIXTEEN            16 * across, or down, + half the area
//   S_DIV, S_WAIT        the sum divided by the area: 35 clocks, or 69 for a
//                        quotient that does not fit 34 bits
//   S_PUT_LOW, _HIGH     a result's two words
//   S_END                `done`
//
// The multiplier takes its two numbers in one clock and has the product
// three clocks later: three of the chip's multipliers, each with the same 18
// bits and 17 of the other number, into registers, and their sum into one
// more.
//
//   state   | MUL1          | MUL2      | MUL3      | ADD1          | ADD2
//   ma, mb  | <- first pair | <- second |           |               |
//   p0..p2  |               |           | the first |  the second   |
//   mp      |               |           |           | first product | second
//   sum     | <- first term |           |           | +/- mp        | +/- mp
//
// The divisions. What is wanted is the quotient rounded to the nearest,
// halves up: half the area is added to the dividend first (rounded down:
// with an odd area that gives the same quotient), and then it is a quotient
// rounded down. The dividend can be below 0, and the divider takes none
// that is. So a multiple of the area is added too, which makes it positive
// and changes the quotient by a number that the 32 bits that are kept do
// not see. Which multiple, there are two ways:
//
//   short   area * 2**33, added to every sum with the half. If the sum is
//           then not below 0 and below area * 2**34, the quotient fits 34
//           bits (the true one is from -2**33 to below 2**33), and the
//           divider leaves out the 34 clocks in which it would take nothing
//           off (`skip`): 34 quotient bits. This is the way of every value
//           whose gradient fits its 32 bits, as far as 100,000 triangles
//           show: a gradient's quotient is below 2**30 either way there, a
//           start value's below 2**32.
//   long    else area * 2**67 more, and all 68 quotient bits, as it was for
//           every division before. A triangle thinner than a pixel gets the
//           words it always got, in the time it always took.
//
// The sum (with area * 2**33 in it) must be below 2**67 either way for the
// long way. It is, without area * 2**33 by a factor of two and more, and
// area * 2**33 is below 2**65:
//
//   vb - va, vc - va   below 2**32 either way (three numbers of 32 bits, all
//                      with a sign or all without)
//   across, down       below 2**49: two products with a number below 2**16
//   dx                 at most 65567 either way: the first pixel is on the
//                      long edge between a and c, or the one beside it
//   dy                 at most 32776: the first row is the vertex's own, or
//                      row 0 with the vertex up to 32768 above it
//   the start's sum    below 2**49 * (65567 + 32776) + 2**31, about 2**65.6
//   16 * across        below 2**53
//
// (The divider checks in simulation, with every division, that the quotient
// fits its 68 bits. That holds for any sum that fits the 68 bits here.)
//
// About 147 clocks an attribute, 1,048 for all seven, where every quotient
// fits (250 and 1,760 where none does). A word is written in the
// clock in which `wr` is high; `done` comes after the last one, never with
// it. A written word may take two clocks to be in the list: no place is read
// after it has been written.
module rast_attr_setup_div (
    input  logic        clk,
    input  logic        rst,       // synchronous, active high

    input  logic        go,        // one clock: work the attributes out

    // All of these stay as they are from `go` to `done`.
    input  logic        shade,     // the list has colour,
    input  logic        texture,   //   S and T,
    input  logic        persp,     //   and with them Q
    input  logic [95:0]        verts,      // a.x, a.y, b.x, b.y, c.x, c.y (a.x lowest), in order from the top
    input  logic [31:0]        area,       // the direction's sum without its sign: above 0
    input  logic               left,       // its sign: the long edge is the right one
    input  logic [10:0]        top_row,    // the first row
    input  logic signed [15:0] long_x,     // the long edge there: its x,
    input  logic signed [16:0] long_step,  //   and its whole step per row

    // The list.
    output logic [5:0]  rd_at,     // a place,
    input  logic [15:0] rd_data,   //   and the word there, in the same clock
    output logic        wr,        // a word for the list
    output logic [5:0]  wr_at,     // its place, 19 to 60
    output logic [15:0] wr_data,

    output logic        busy,      // from the clock after `go` to the clock before `done`: a flip-flop
    output logic        done       // one clock
);
    typedef enum logic [3:0] {
        S_IDLE,
        S_VALUE, S_GET, S_USE,
        S_MUL1, S_MUL2, S_MUL3, S_ADD1, S_ADD2, S_KEEP,
        S_SIXTEEN,
        S_DIV, S_WAIT, S_PUT_LOW, S_PUT_HIGH,
        S_END
    } state_t;

    typedef enum logic [2:0] {V_Z, V_B, V_G, V_R, V_S, V_T, V_Q} value_t;
    typedef enum logic [1:0] {J_ACROSS, J_DOWN, J_STEP, J_START} job_t;

    state_t      state;
    value_t      value;    // the attribute in hand
    job_t        job;      // which two products
    logic [1:0]  part;     // which of an attribute's three results: 0 per pixel, 1 per row, 2 the start
    logic [2:0]  k;        // counts an attribute's per-vertex words

    // ---- the attribute in hand: where it is, where it goes ------------------------------
    wire wide = value == V_S || value == V_T || value == V_Q;   // 32 bits a vertex, in two words
    wire byte_each = value == V_B || value == V_G || value == V_R;

    logic [5:0] first;     // the place of its first per-vertex word,
    logic [5:0] base;      //   and of its six words
    always_comb unique case (value)
        V_Z:     {first, base} = {6'd19, 6'd19};
        V_B:     {first, base} = {6'd26, 6'd37};
        V_G:     {first, base} = {6'd25, 6'd31};
        V_R:     {first, base} = {6'd25, 6'd25};
        V_S:     {first, base} = {6'd43, 6'd43};
        V_T:     {first, base} = {6'd49, 6'd49};
        default: {first, base} = {6'd55, 6'd55};
    endcase

    // The attribute after it, if there is one.
    value_t next;
    logic   last;
    always_comb begin
        last = 1'b0;
        next = V_Z;
        unique case (value)
            V_Z:     if (shade) next = V_B; else if (texture) next = V_S; else last = 1'b1;
            V_B:     next = V_G;
            V_G:     next = V_R;
            V_R:     if (texture) next = V_S; else last = 1'b1;
            V_S:     next = V_T;
            V_T:     if (persp) next = V_Q; else last = 1'b1;
            default: last = 1'b1;
        endcase
    end

    // ---- a per-vertex value, from one word of the list or two ----------------------------
    logic        [15:0] word;      // the word read,
    logic        [15:0] low;       //   and the one before it: a wide number's low half
    logic signed [32:0] va;        // the value at vertex a,
    logic signed [32:0] to_b;      //   and from there to b
    logic signed [32:0] to_c;      //   and to c: each below 2**32 either way

    // In 1/65536: a whole number 16 bits up; S and T with their sign, Q without.
    wire signed [32:0] whole = wide            ? {value != V_Q && word[15], word, low}
                             : value == V_Z    ? {1'b0, word, 16'd0}
                             : value == V_R    ? {9'd0, word[15:8], 16'd0}
                             :                   {9'd0, word[7:0], 16'd0};
    /* verilator lint_off UNUSEDSIGNAL */
    wire signed [33:0] from_a = 34'(whole) - 34'(va);   // fits 33 bits: see the top
    /* verilator lint_on UNUSEDSIGNAL */

    // ---- the triangle, as edge setup has it --------------------------------------------
    wire signed [15:0] ax = verts[15:0];
    wire signed [15:0] ay = verts[31:16];
    wire signed [15:0] bx = verts[47:32];
    wire signed [15:0] by = verts[63:48];
    wire signed [15:0] cx = verts[79:64];
    wire signed [15:0] cy = verts[95:80];

    wire signed [17:0] b_right = 18'(bx) - 18'(ax);     // b.x - a.x
    wire signed [17:0] c_right = 18'(cx) - 18'(ax);
    wire signed [17:0] b_down  = 18'(by) - 18'(ay);     // b.y - a.y: not below 0
    wire signed [17:0] c_down  = 18'(cy) - 18'(ay);

    // From vertex a to the centre of the first pixel: the long edge's in the
    // top row, or the one before it where the row is walked to the left.
    /* verilator lint_off UNUSEDSIGNAL */
    wire signed [20:0] dx_wide = 21'(signed'({long_x, 4'b1000})) - 21'(ax) - (left ? 21'sd16 : 21'sd0);
    /* verilator lint_on UNUSEDSIGNAL */
    wire signed [17:0] dx = dx_wide[17:0];
    wire signed [17:0] dy = 18'({3'b000, top_row, 4'b1000}) - 18'(ay);

    // What every sum that is divided gets added: half the area, for
    // rounding, and area * 2**33, for a dividend that is not below 0. The
    // two do not meet: one ends at bit 30, the other begins at bit 33.
    wire        [67:0] added = {3'd0, area, 2'b00, area[31:1]};

    // ---- the multiplier and the sum ------------------------------------------------------
    logic signed [49:0] ma;
    logic signed [17:0] mb;
    logic signed [35:0] p0, p1, p2;   // mb times ma's bits 16..0, 33..17 and 49..34 (which have the sign)
    logic signed [67:0] mp;           // ma * mb, three clocks after they are there
    logic signed [67:0] sum;
    logic signed [49:0] across, down;
    logic        [31:0] result;       // a quotient with what is added to it: the two words to write
    logic        [31:0] stepped;      // the step times "per pixel", low 32 bits

    always_ff @(posedge clk) begin
        p0 <= $signed({1'b0, ma[16:0]}) * mb;
        p1 <= $signed({1'b0, ma[33:17]}) * mb;
        p2 <= $signed({{2{ma[49]}}, ma[49:34]}) * mb;
        mp <= 68'(p0) + (68'(p1) <<< 17) + (68'(p2) <<< 34);
    end

    // A job's two pairs.
    logic signed [49:0] pair1_a, pair2_a;
    logic signed [17:0] pair1_b, pair2_b;
    always_comb unique case (job)
        J_ACROSS: {pair1_a, pair1_b, pair2_a, pair2_b} = {50'(to_b), c_down, 50'(to_c), b_down};
        J_DOWN:   {pair1_a, pair1_b, pair2_a, pair2_b} = {50'(to_c), b_right, 50'(to_b), c_right};
        J_STEP:   {pair1_a, pair1_b, pair2_a, pair2_b} = {50'(signed'(result)), 18'(long_step), 50'sd0, 18'sd0};
        default:  {pair1_a, pair1_b, pair2_a, pair2_b} = {across, dx, down, dy};
    endcase

    // across and down are "the first product less the second", and the
    // other way round where the direction's sum was below 0.
    wire two_sided = job == J_ACROSS || job == J_DOWN;
    wire less1     = two_sided && left;
    wire less2     = two_sided && !left;

    // ---- the divider -----------------------------------------------------------------
    // The short way, if the sum is from 0 to below area * 2**34: then it is
    // the dividend as it is, and its quotient fits 34 bits. Else the sum
    // with area * 2**67 added: its sign taken off the area, beside its lower
    // 67 bits.
    wire        fits     = sum[67:66] == 2'b00 && sum[65:34] < area;
    wire [99:0] dividend = fits ? {34'd0, sum[65:0]} : {33'({1'b0, area}) - 33'(sum[67]), sum[66:0]};

    logic        div_done;
    /* verilator lint_off UNUSEDSIGNAL */
    logic        div_busy;
    logic [67:0] div_q;           // the quotient plus 2**33, or that plus 2**67: the low 32 bits are kept
    logic [31:0] div_r;
    /* verilator lint_on UNUSEDSIGNAL */

    div_serial #(.QW(68), .DW(32), .SKIP(34)) u_div (
        .clk,
        .rst,
        .start    (state == S_DIV),
        .skip     (fits),
        .dividend,
        .divisor  (area),
        .busy     (div_busy),
        .done     (div_done),
        .quotient (div_q),
        .remainder(div_r)
    );

    // ---- one thing after another ---------------------------------------------------------
    // Where a result's two words go: per pixel last of the six, the start first.
    wire [5:0] put_at = base + (part == 2'd0 ? 6'd4 : part == 2'd1 ? 6'd2 : 6'd0);

    task automatic put(input logic [5:0] at, input logic [15:0] data);
        wr      <= 1'b1;
        wr_at   <= at;
        wr_data <= data;
    endtask

    always_ff @(posedge clk) begin
        wr   <= 1'b0;
        done <= 1'b0;

        unique case (state)
            S_IDLE: if (go) begin
                value <= V_Z;
                busy  <= 1'b1;
                state <= S_VALUE;
            end

            // An attribute's per-vertex words: three, or six for a wide one.
            S_VALUE: begin
                rd_at <= first;
                k     <= 3'd0;
                state <= S_GET;
            end
            S_GET: begin
                word  <= rd_data;
                state <= S_USE;
            end
            S_USE: begin
                if (wide && !k[0]) low <= word;
                else unique case (wide ? k[2:1] : k[1:0])
                    2'd0:    va   <= whole;
                    2'd1:    to_b <= from_a[32:0];
                    default: to_c <= from_a[32:0];
                endcase
                k     <= k + 3'd1;
                rd_at <= rd_at + (byte_each ? 6'd2 : 6'd1);
                if (k == (wide ? 3'd5 : 3'd2)) begin
                    job   <= J_ACROSS;
                    state <= S_MUL1;
                end else state <= S_GET;
            end

            // Two products, added up.
            S_MUL1: begin
                ma    <= pair1_a;
                mb    <= pair1_b;
                sum   <= job == J_START ? 68'(added) : 68'sd0;
                state <= S_MUL2;
            end
            S_MUL2: begin
                ma    <= pair2_a;
                mb    <= pair2_b;
                state <= S_MUL3;
            end
            S_MUL3: state <= S_ADD1;
            S_ADD1: begin
                sum   <= less1 ? sum - mp : sum + mp;
                state <= S_ADD2;
            end
            S_ADD2: begin
                sum   <= less2 ? sum - mp : sum + mp;
                state <= S_KEEP;
            end
            S_KEEP: unique case (job)
                J_ACROSS: begin
                    across <= sum[49:0];
                    job    <= J_DOWN;
                    state  <= S_MUL1;
                end
                J_DOWN: begin
                    down  <= sum[49:0];
                    part  <= 2'd0;
                    state <= S_SIXTEEN;
                end
                J_STEP: begin
                    stepped <= sum[31:0];
                    state   <= S_SIXTEEN;
                end
                default: state <= S_DIV;             // the start's sum is the dividend as it is
            endcase

            // What "per pixel" and "per row" are a quotient of.
            S_SIXTEEN: begin
                sum   <= 68'(signed'({part == 2'd0 ? across : down, 4'b0000})) + 68'(added);
                state <= S_DIV;
            end

            S_DIV: state <= S_WAIT;
            S_WAIT: if (div_done) begin
                unique case (part)
                    2'd0:    result <= div_q[31:0];
                    2'd1:    result <= div_q[31:0] + stepped;
                    default: result <= div_q[31:0] + va[31:0] + (wide ? 32'd0 : 32'h0000_8000);
                endcase
                state <= S_PUT_LOW;
            end
            S_PUT_LOW: begin
                put(put_at, result[15:0]);
                state <= S_PUT_HIGH;
            end
            S_PUT_HIGH: begin
                put(put_at + 6'd1, result[31:16]);
                part <= part + 2'd1;
                unique case (part)
                    2'd0: begin                      // "per pixel" is in `result`: times the step
                        job   <= J_STEP;
                        state <= S_MUL1;
                    end
                    2'd1: begin
                        job   <= J_START;
                        state <= S_MUL1;
                    end
                    default: begin
                        value <= next;
                        state <= last ? S_END : S_VALUE;
                    end
                endcase
            end

            S_END: begin
                done  <= 1'b1;
                busy  <= 1'b0;
                state <= S_IDLE;
            end

            default: state <= S_IDLE;
        endcase

        if (rst) begin
            state <= S_IDLE;
            wr    <= 1'b0;
            done  <= 1'b0;
            busy  <= 1'b0;
        end
    end

    // ---- what the user promises ------------------------------------------------------
    // Assumed in a proof, checked in simulation (rtl/common/promise.sv), and
    // not in the hardware.
    promise not_go_while_busy (.clk, .rst, .kept(!(go && busy)));
    promise an_area_above_0   (.clk, .rst, .kept(!go || area != 32'd0));
endmodule
