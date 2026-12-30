// Attribute setup, a triangle's interpolants from its vertex attributes: for
// each attribute the six words of the rasteriser's list (its start value,
// its gradient per row, its gradient per pixel; 32 bits each, low half
// first).
//
// What comes out is defined by `attr_setup_words` in
// sim/models/raster_model.py, word for word; docs/attribute-reciprocal.md
// says why it is these sums. In short, with a, b, c the vertices from top to
// bottom (sixteenths of a pixel), and va, vb, vc an attribute's values at
// them (a whole number of 1/65536):
//
//   across = (vb - va) * (c.y - a.y) - (vc - va) * (b.y - a.y)
//   down   = (vc - va) * (b.x - a.x) - (vb - va) * (c.x - a.x)
//            (both with the other sign if the direction's sum was below 0;
//            `area` is that sum without its sign)
//   along  = across * dx + down * dy
//
//   per pixel = q(16 * across)
//   per row   = q(16 * down) + step * per pixel
//   start     = va + q(along)
//               and half a unit (32768) more for depth and colour
//
// across / area is what the attribute changes by per sixteenth of a pixel to
// the right, down / area the same downwards. `step` is the whole pixels that
// the long edge moves per row; dx and dy are the way from vertex a to the
// centre of the first row's first pixel. Each of the three is kept as its
// low 32 bits.
//
// q(d) is d divided by the area, to the nearest, by a multiplication: the
// area's reciprocal is made once a triangle (rtl/rast/rast_attr_recip.sv:
// `inverse`, 34 bits, and `shift`), and
//
//   q(d) = ((d * inverse >> (64 - shift)) + 1) >> 1
//
// which is the exact quotient rounded to the nearest, or the whole number
// next to that towards 0, for every quotient that fits its 32 bits.
//
// The attributes, in the order they are worked out, where the list has them
// at the vertices (top, middle, bottom) and where their six words go:
//
//   depth    words 19, 20, 21, a whole number each          to 19..24
//   blue     the low bytes of words 26, 28, 30              to 37..42
//   green    the low bytes of words 25, 27, 29              to 31..36
//   alpha    the high bytes of words 26, 28, 30             to 74..79
//   red      the high bytes of words 25, 27, 29             to 25..30
//   S, T     words 43..48 and 49..54: 32 bits a vertex,
//            low half first, with a sign                    to the same places
//   Q        words 55..60, the same without a sign          to 55..60
//   S2, T2   words 62..67 and 68..73, like S and T          to the same places
//
// With `persp_color` (docs/perspective-colour.md) the colours are C, a colour
// times 1/w, and have 32 bits a vertex, low half first, where their six words
// go, as S and T have; and they get no half unit. Then there is Q too, with
// texture or without.
//
// Colour with `shade`, and alpha with that and `with_alpha`; S and T with
// `texture`, Q with `persp` too, S2 and T2 (the second texture's) with
// `texture` and `two`.
//
// How. A pipeline: an attribute enters every six clocks and the attributes
// follow each other through the same registers and four multipliers. Six,
// because an attribute has at most six words to read, six products with the
// reciprocal's two halves, and six words to write, each one a clock. Every
// register takes what it takes in a fixed clock of the six (`phase`), valid
// attribute or not; only the reading and the writing know which attributes
// there are. Below, a clock's number counts from the attribute's first, and
// "by clock n" means: in the register from that clock on.
//
//   clock      what
//   0..5       the per-vertex words are read, one a clock (three words: in
//              clocks 1, 3, 5), and `word` has each a clock later
//   3, 5, 7    va; vb - va; vc - va
//   6..9       multiplier 1 takes (vb - va) with c.y - a.y and with
//              c.x - a.x, then (vc - va) with b.y - a.y and with b.x - a.x:
//              33 by 18 bits, its product two clocks after its numbers
//   11, 12     across; down
//   12, 13     multiplier 3 takes across with dx, down with dy: 50 by 18 bits
//   16         along
//   14..19     multiplier 2 takes 16 * across, 16 * down and along, each
//              with the lower 17 bits of `inverse` and then the upper 17: 68
//              by 17 bits
//   18, 20, 22 a dividend's two products added up: d * inverse
//   19, 21, 23 moved right by 64 - shift
//   20, 22, 24 one added, the last place dropped: q, 32 bits
//   21, 22     multiplier 4 takes "per pixel" with the step: 32 by 17 bits,
//              the lower 32 of the product
//   21, 23, 25 a result: per pixel; per row; start
//   22..27     its two words are written, low half first
//
// So the next attribute's first word is read while this one's products are
// under way, and five attributes at most are in the pipeline at once. The
// per-vertex words and the results may be in one list or in two (as they are
// now, rtl/rast/rast_regs.sv): no place is read after its result has been written. An attribute's six
// words go where only its own per-vertex words were, or (red) where the
// colours were, and red is the last of the colours to be read. (In
// perspective a colour's words are only its own.)
//
// A word is written in the clock in which `wr` is high; `done` comes after
// the last one, never with it. 28 clocks from `go` to `done` with depth
// only, six more for each attribute more: 64 with depth, the colours, S, T
// and Q, 82 with all ten. (If the
// reciprocal is not there at `go`, the pipeline waits for it. Edge setup
// takes longer than the reciprocal, so with edge setup as it is this does
// not happen.)
//
// The sizes:
//
//   vb - va, vc - va   below 2**32 either way (three numbers of 32 bits, all
//                      with a sign or all without)
//   across, down       below 2**49: two products with a number below 2**16
//   dx                 at most 65567 either way: the first pixel is on the
//                      long edge between a and c, or the one beside it
//   dy                 at most 32776: the first row is the vertex's own, or
//                      row 0 with the vertex up to 32768 above it
//   along              below 2**49 * (65567 + 32776), about 2**65.6
//   d * inverse        d has 68 bits, the reciprocal 34: 102 bits. A result
//                      is 33 of them, from bit 64 - shift on, so bits 33 to
//                      96 at the most. The lower product's bits 0 to 16 and
//                      everything above bit 96 are not kept.
module rast_attr_setup (
    input  logic        clk,
    input  logic        rst,       // synchronous, active high

    input  logic        area_known, // one clock, well before `go`: `area` is there, and stays
    input  logic        go,        // one clock: work the attributes out

    // All of these stay as they are from `go` to `done`.
    input  logic        shade,     // the list has colour,
    input  logic        with_alpha, //   and with it alpha,
    input  logic        persp_color, //   both in perspective (only with `shade` and `persp`)
    input  logic        texture,   //   S and T,
    input  logic        persp,     //   and with them Q,
    input  logic        two,       //   and with them S2 and T2
    input  logic [95:0]        verts,      // a.x, a.y, b.x, b.y, c.x, c.y (a.x lowest), in order from the top
    input  logic [31:0]        area,       // the direction's sum without its sign: above 0
    input  logic               left,       // its sign: the long edge is the right one
    input  logic [10:0]        top_row,    // the first row
    input  logic signed [15:0] long_x,     // the long edge there: its x,
    input  logic signed [16:0] long_step,  //   and its whole step per row

    // The per-vertex words, and the parameter list for the results.
    output logic [6:0]  rd_at,     // a place,
    input  logic [15:0] rd_data,   //   and the per-vertex word there, in the same clock
    output logic        wr,        // a word for the list
    output logic [6:0]  wr_at,     // its place, 19 to 79
    output logic [15:0] wr_data,

    output logic        busy,      // from the clock after `go` to the clock before `done`: a flip-flop
    output logic        done       // one clock
);
    typedef enum logic [3:0] {V_Z, V_B, V_G, V_A, V_R, V_S, V_T, V_Q, V_S2, V_T2} value_t;

    // ---- the reciprocal ------------------------------------------------------------------
    logic        recip_ready;
    logic [33:0] inverse;
    logic [4:0]  shift;

    rast_attr_recip u_recip (
        .clk,
        .rst,
        .go     (area_known),
        .area,
        .ready  (recip_ready),
        .inverse,
        .shift
    );

    // ---- which attribute is where ----------------------------------------------------------
    // The attribute after one, if there is one.
    function automatic logic [4:0] after(input value_t value);    // {it is the last, the next}
        unique case (value)
            V_Z:     return shade ? {1'b0, V_B} : texture ? {1'b0, V_S} : {1'b1, V_Z};
            V_B:     return {1'b0, V_G};
            V_G:     return with_alpha ? {1'b0, V_A} : {1'b0, V_R};
            V_A:     return {1'b0, V_R};      // (red's results go where the colours were: it is read last)
            V_R:     return texture ? {1'b0, V_S} : persp_color ? {1'b0, V_Q} : {1'b1, V_Z};
            V_S:     return {1'b0, V_T};
            V_T:     return persp ? {1'b0, V_Q} : two ? {1'b0, V_S2} : {1'b1, V_Z};
            V_Q:     return (two && texture) ? {1'b0, V_S2} : {1'b1, V_Z};
            V_S2:    return {1'b0, V_T2};
            default: return {1'b1, V_Z};
        endcase
    endfunction

    // Where an attribute's first per-vertex word is, and its six words.
    function automatic logic [6:0] first_of(input value_t value);
        unique case (value)
            V_Z:     return 7'd19;
            V_B:     return persp_color ? 7'd37 : 7'd26;
            V_G:     return persp_color ? 7'd31 : 7'd25;
            V_A:     return persp_color ? 7'd74 : 7'd26;
            V_R:     return 7'd25;
            V_S:     return 7'd43;
            V_T:     return 7'd49;
            V_Q:     return 7'd55;
            V_S2:    return 7'd62;
            default: return 7'd68;
        endcase
    endfunction

    function automatic logic [6:0] base_of(input value_t value);
        unique case (value)
            V_Z:     return 7'd19;
            V_B:     return 7'd37;
            V_G:     return 7'd31;
            V_A:     return 7'd74;
            V_R:     return 7'd25;
            V_S:     return 7'd43;
            V_T:     return 7'd49;
            V_Q:     return 7'd55;
            V_S2:    return 7'd62;
            default: return 7'd68;
        endcase
    endfunction

    function automatic logic is_wide(input value_t value);       // 32 bits a vertex, in two words
        return value == V_S || value == V_T || value == V_Q || value == V_S2 || value == V_T2
            || (persp_color && (value == V_R || value == V_G || value == V_B || value == V_A));
    endfunction

    logic        waiting;      // `go` has come, and the reciprocal is not there yet
    logic        running;      // the pipeline's clocks are counted
    logic [2:0]  phase;        // 0 to 5: the clock of the six
    logic [4:0]  since;        // clocks since the pipeline's first, up to 21: the first result is there by clock 21
    logic        reading;      // there are attributes still to be read
    value_t      rd_value;     // the attribute whose words are read,
    value_t      in_value;     //   the one whose values are being made of them (the same, from a clock later),
    logic        in_there;     //   if there is one: after the last, the clocks go on for those still inside
    logic        writing;      // the first result has come out, and the last has not
    value_t      wr_value;     //   and the attribute whose results are written
    logic        ending;       // the last word is written: `done` next

    // The attribute that is read after `rd_value`, and where its words are: from registers, for it is
    // looked at in the last of an attribute's six clocks only, and `rd_value` is steady through all six. (In one clock, the
    // mode, what comes next, its first place and the choice for `rd_at` were nine LUTs one after
    // the other, and the slowest path in five placements of 16.)
    value_t      rd_next;
    logic        rd_last;      // there is none
    logic [6:0]  next_at;      // its first word,
    logic        next_wide;    //   and whether it has two words a vertex;
    logic        rd_wide;      //   the same of `rd_value`

    always_ff @(posedge clk) begin
        {rd_last, rd_next} <= after(rd_value);
        next_at   <= first_of(rd_next);
        next_wide <= is_wide(rd_next);
    end

    wire value_t wr_next = value_t'(after(wr_value)[3:0]);
    wire         wr_last = after(wr_value)[4];

    // ---- a per-vertex value, from one word of the list or two ----------------------------
    logic        [15:0] word;      // the word read,
    logic        [15:0] low;       //   and the one before it: a wide number's low half
    logic signed [32:0] va;        // the value at vertex a,
    logic signed [32:0] to_b;      //   and from there to b
    logic signed [32:0] to_c;      //   and to c: each below 2**32 either way

    wire in_wide = is_wide(in_value);

    // In 1/65536: a whole number 16 bits up; S, T, S2, T2 and C with their sign, Q without.
    wire signed [32:0] whole = in_wide           ? {in_value != V_Q && word[15], word, low}
                             : in_value == V_Z   ? {1'b0, word, 16'd0}
                             : in_value == V_R || in_value == V_A ? {9'd0, word[15:8], 16'd0}
                             :                     {9'd0, word[7:0], 16'd0};
    /* verilator lint_off UNUSEDSIGNAL */
    wire signed [33:0] from_a = 34'(whole) - 34'(va);   // fits 33 bits: see the top
    /* verilator lint_on UNUSEDSIGNAL */

    // What the start value is the quotient added to, kept for each attribute
    // until its quotient is there: the value at vertex a, and with it the
    // half unit of depth and colour (whose value has nothing below bit 16).
    // (The one register here that must not take what a clock without an
    // attribute brings: the last attribute's is still waiting in it then.)
    logic [31:0] kept [16];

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

    // ---- multiplier 1: across and down ----------------------------------------------------
    // Two of the chip's multipliers, each with the same 18 bits and 17 or 16
    // of the other number, into registers; their sum into one more.
    logic signed [32:0] m1a;
    logic signed [17:0] m1b;
    logic signed [35:0] m1p0, m1p1;
    logic signed [50:0] m1p;          // m1a * m1b, two clocks after they are there
    logic signed [50:0] first_a;      // (vb - va) * (c.y - a.y),
    logic signed [50:0] first_d;      //   and * (c.x - a.x): each waits for the product it is taken off, or from
    logic signed [49:0] across, down;

    /* verilator lint_off UNUSEDSIGNAL */
    wire signed [50:0] across_now = left ? m1p - first_a : first_a - m1p;   // fits 50 bits: see the top
    wire signed [50:0] down_now   = left ? first_d - m1p : m1p - first_d;
    /* verilator lint_on UNUSEDSIGNAL */

    // ---- multiplier 3: along ---------------------------------------------------------------
    logic signed [49:0] m3a;
    logic signed [17:0] m3b;
    logic signed [35:0] m3p0, m3p1, m3p2;
    logic signed [67:0] m3p;          // m3a * m3b, two clocks after they are there
    logic signed [67:0] along_first;  // across * dx
    logic signed [67:0] along;

    // ---- multiplier 2: times the reciprocal ----------------------------------------------
    // Four of the chip's multipliers: 17 bits of the reciprocal with the
    // dividend's four parts of 17 bits. Only the top part has a sign, so the
    // four products are put side by side two and two, and those two added.
    logic signed [67:0] m2a;
    logic        [16:0] m2b;
    /* verilator lint_off UNUSEDSIGNAL */
    logic signed [35:0] m2p0, m2p1, m2p2, m2p3;   // (the first three are not below 0: 34 bits)
    logic signed [84:0] m2p;          // m2a * m2b, two clocks after they are there
    /* verilator lint_on UNUSEDSIGNAL */
    logic signed [67:0] lower;        // the product with the lower half, without its bits 0 to 16
    logic        [63:0] full;         // d * inverse: its bits 33 to 96
    logic        [32:0] moved;        // (d * inverse) >> (64 - shift), the lower 33 bits
    logic        [31:0] q;            // the quotient

    /* verilator lint_off UNUSEDSIGNAL */
    wire [79:0] full_now  = 80'(lower) + m2p[79:0];     // bits 17 to 96; the lower 16 of them are not kept
    wire [32:0] moved_up  = moved + 33'd1;
    /* verilator lint_on UNUSEDSIGNAL */

    // ---- multiplier 4: the step times "per pixel" ---------------------------------------
    /* verilator lint_off UNUSEDSIGNAL */
    logic signed [35:0] m4p0, m4p1;
    /* verilator lint_on UNUSEDSIGNAL */
    logic        [31:0] stepped;      // the product's lower 32 bits
    logic        [31:0] result;       // the two words to write

    always_ff @(posedge clk) begin
        // The multipliers, in every clock.
        m1p0 <= $signed({1'b0, m1a[16:0]}) * m1b;
        m1p1 <= $signed({{2{m1a[32]}}, m1a[32:17]}) * m1b;
        m1p  <= 51'(m1p0) + (51'(m1p1) <<< 17);

        m3p0 <= $signed({1'b0, m3a[16:0]}) * m3b;
        m3p1 <= $signed({1'b0, m3a[33:17]}) * m3b;
        m3p2 <= $signed({{2{m3a[49]}}, m3a[49:34]}) * m3b;
        m3p  <= 68'(m3p0) + (68'(m3p1) <<< 17) + (68'(m3p2) <<< 34);

        m2p0 <= $signed({1'b0, m2a[16:0]})  * $signed({1'b0, m2b});
        m2p1 <= $signed({1'b0, m2a[33:17]}) * $signed({1'b0, m2b});
        m2p2 <= $signed({1'b0, m2a[50:34]}) * $signed({1'b0, m2b});
        m2p3 <= $signed({m2a[67], m2a[67:51]}) * $signed({1'b0, m2b});
        m2p  <= 85'({m2p2[33:0], m2p0[33:0]}) + (85'(signed'({m2p3, m2p1[33:0]})) <<< 17);

        m4p0 <= $signed({1'b0, q[16:0]}) * 18'(long_step);
        m4p1 <= $signed({3'b000, q[31:17]}) * 18'(long_step);
        stepped <= m4p0[31:0] + {m4p1[14:0], 17'd0};

        // What follows a product without being asked: the lower product
        // waits, the two are added, moved, rounded.
        moved <= full[6'd31 - 6'(shift) +: 33];
        q     <= moved_up[32:1];

        // The list's word, and the one before it.
        word <= rd_data;
        low  <= word;

        // Each thing in its clock of the six.
        unique case (phase)
            3'd0: begin
                to_c <= from_a[32:0];
                m1a  <= to_b;
                m1b  <= c_right;
                m3a  <= down;
                m3b  <= dy;
                m2b  <= inverse[33:17];
                lower  <= m2p[84:17];
                result <= q + kept[wr_value];
            end
            3'd1: begin
                m1a  <= to_c;
                m1b  <= b_down;
                m2a  <= 68'(signed'({across, 4'b0000}));
                m2b  <= inverse[16:0];
                full <= full_now[79:16];
            end
            3'd2: begin
                va   <= whole;
                if (in_there) kept[in_value] <= {whole[31:16], in_wide ? whole[15:0] : 16'h8000};
                m1a  <= to_c;
                m1b  <= b_right;
                first_a     <= m1p;
                along_first <= m3p;
                m2b  <= inverse[33:17];
                lower  <= m2p[84:17];
                result <= q;
            end
            3'd3: begin
                first_d <= m1p;
                along   <= along_first + m3p;
                m2a  <= 68'(signed'({down, 4'b0000}));
                m2b  <= inverse[16:0];
                full <= full_now[79:16];
            end
            3'd4: begin
                to_b   <= from_a[32:0];
                across <= across_now[49:0];
                m2b    <= inverse[33:17];
                lower  <= m2p[84:17];
                result <= q + stepped;
            end
            default: begin
                m1a  <= to_b;
                m1b  <= c_down;
                down <= down_now[49:0];
                m3a  <= across;
                m3b  <= dx;
                m2a  <= along;
                m2b  <= inverse[16:0];
                full <= full_now[79:16];
            end
        endcase
    end

    // ---- the clocks, the reading and the writing ---------------------------------------
    task automatic put(input logic [6:0] at, input logic [15:0] data);
        wr      <= 1'b1;
        wr_at   <= at;
        wr_data <= data;
    endtask

    wire [6:0] base = base_of(wr_value);

    always_ff @(posedge clk) begin
        wr   <= 1'b0;
        done <= 1'b0;

        if (go) busy <= 1'b1;

        // (`ready` is still the triangle's before in the clock of `area_known`.)
        if ((go || waiting) && (!recip_ready || area_known)) waiting <= 1'b1;
        else if (go || waiting) begin                // the pipeline's first clock is the next one
            waiting  <= 1'b0;
            running  <= 1'b1;
            phase    <= 3'd0;
            since    <= 5'd0;
            reading  <= 1'b1;
            rd_value <= V_Z;
            rd_at    <= first_of(V_Z);
            rd_wide  <= 1'b0;                        // (depth is one word a vertex)
            writing  <= 1'b0;
            wr_value <= V_Z;
        end else if (running) begin
            phase <= phase == 3'd5 ? 3'd0 : phase + 3'd1;
            if (since != 5'd21) since <= since + 5'd1;

            // Reading: a wide attribute's six words in the six clocks, the
            // three of another in clocks 1, 3 and 5.
            if (phase == 3'd0) {in_there, in_value} <= {reading, rd_value};
            if (reading) begin
                if (phase == 3'd5) begin
                    if (rd_last) reading <= 1'b0;
                    else begin
                        rd_value <= rd_next;
                        rd_at    <= next_at;
                        rd_wide  <= next_wide;
                    end
                end else if (rd_wide) rd_at <= rd_at + 7'd1;
                else if (phase == 3'd2 || phase == 3'd4) rd_at <= rd_at + (rd_value == V_Z ? 7'd1 : 7'd2);
            end

            // Writing: the first result is in `result` in clock 21, which is
            // a clock 3 of the six. Per pixel last of the six words, the
            // start first.
            if (since == 5'd20) writing <= 1'b1;
            if (writing) unique case (phase)
                3'd3:    put(base + 7'd4, result[15:0]);
                3'd4:    put(base + 7'd5, result[31:16]);
                3'd5:    put(base + 7'd2, result[15:0]);
                3'd0:    put(base + 7'd3, result[31:16]);
                3'd1:    put(base + 7'd0, result[15:0]);
                default: begin
                    put(base + 7'd1, result[31:16]);
                    if (wr_last) begin
                        writing <= 1'b0;
                        ending  <= 1'b1;
                    end else wr_value <= wr_next;
                end
            endcase

            if (ending) begin
                ending  <= 1'b0;
                running <= 1'b0;
                busy    <= 1'b0;
                done    <= 1'b1;
            end
        end

        if (rst) begin
            waiting <= 1'b0;
            running <= 1'b0;
            reading <= 1'b0;
            writing <= 1'b0;
            ending  <= 1'b0;
            wr      <= 1'b0;
            done    <= 1'b0;
            busy    <= 1'b0;
        end
    end

    // ---- what the user promises ------------------------------------------------------
    // Assumed in a proof, checked in simulation (rtl/common/promise.sv), and
    // not in the hardware.
    promise not_go_while_busy (.clk, .rst, .kept(!(go && busy)));
    promise an_area_above_0   (.clk, .rst, .kept(!go || area != 32'd0));
endmodule
