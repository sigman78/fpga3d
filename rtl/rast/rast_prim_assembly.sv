// Primitive assembly: a triangle's list of vertex words, made of three
// vertices that are in the vertex buffer. Edge and attribute setup go on
// from there (rtl/rast/rast_regs.sv, which keeps the words where each is
// read). "The list" is that one here, and not yet the parameter list, whose
// places have the same numbers.
//
// What comes out is defined by `assemble` in sim/models/raster_model.py, word
// for word; docs/triangle-setup.md says what it is for. A vertex is 16 words
// in the vertex buffer, of which these are in use:
//
//   0, 1     x and y, sixteenths of a pixel, signed
//   2        depth
//   3, 4     red and green; alpha (or anything) and blue
//   5..8     u and v in texels, 32 bits each, low half first, signed, 16.16
//   9, 10    1/w: a 32-bit floating point number, low half first: 23 bits of
//            the mantissa, 8 of the exponent, the sign (not looked at)
//   11..14   u2 and v2, the second texture's: 32 bits each, like u and v
//
// and the list's places are:
//
//   0..5     x and y of the top vertex, the middle one, the bottom one
//   19..21   their depths
//   25..30   with shading: their two colour words
//   25..42   or, with colour in perspective: C for red at the three, two words
//            each, then for green, for blue
//   74..79   and with vertex alpha for alpha
//   43..48   with texture: u at the three, two words each (in perspective: S)
//   49..54   v the same (in perspective: T)
//   55..60   in perspective, with texture or colour in perspective: Q the same
//   61       nothing: the triangle LOD goes there (rast_triangle_lod.sv)
//   62..67   with two textures: u2 at the three (in perspective: S2, by the
//            same Q)
//   68..73   v2 the same (in perspective: T2)
//
// The steps:
//
//   S_KEYS     x and y of the three vertices, in index order
//   S_COMPARE  top to bottom by y, then left to right by x: each pair
//   S_ORDER    compared (two at the same place stay in the order they came
//              in); who is first, second, third; and whether that order
//              reverses the triangle's winding (`swapped`: an odd number of
//              pairs changed places)
//   S_COPY     for the top vertex, the middle one, the bottom one: its words
//              0 to 8 and 11 to 14 that the mode has, each to its place in
//              the list. Without texture, or in perspective, none from 5 on;
//              with colour in perspective not 3 and 4.
//   in perspective only (and with texture, or colour in perspective):
//   S_W        1/w of the three: each number's mantissa with its first 1 at
//              bit 30, its exponent beside it (exponent 0: the number is
//              0), and the largest exponent
//   S_SCALE    each whose exponent is less than the largest is moved right a
//              bit at a time, and its exponent goes up by one, until all
//              three are the same (or 31 times: nothing is left then). They
//              are Q now. The nearest vertex's Q is so between 2**30 and
//              2**31 wherever the triangle is, and what is interpolated
//              across it keeps its bits
//   S_Q        Q's six words
//   S_COLOR    with colour in perspective: for each vertex, red, green, blue
//              and, with vertex alpha, alpha: the part, 0 to 255, moved left
//              20 bits, times the vertex's Q, and bits 59 to 28 of the product
//              plus 2**27 are C
//   S_UV       for each vertex, u, then v, and with two textures u2 and v2:
//              its two words, times the vertex's Q, and bits 59 to 28 of
//              the product plus 2**27 are S (or T, S2, T2): u * Q / 2**28
//              rounded to the nearest, halves up
//   S_END      `done`
//
// The product is 32 bits (signed) by 32 (not signed), in four multiplier
// blocks of 18 by 18: each number's halves, the four products in registers,
// then their sum.
//
// The vertex buffer is a block RAM, with a register on either side of it
// here: its address comes from one, `rd_at`, and its word, which is there
// late in the clock after the address, is taken into one, `rd_q`, before
// anything is done with it. (Without them, the way into the RAM's address
// and the way out of the RAM into the registers below were the design's
// slowest paths in several placements: the RAM is seldom near.) So a word
// is in `rd_q` three clocks after it is asked for. What it is for goes
// along in three registers, `a1` to `a3`: when a word is in `rd_q`, `a3`
// says whose it is. Words can so be asked for one after another with
// nothing in between, and those for one step while the step before is
// still at work.
//
// S_UV, six clocks for each of a vertex's two or four values (its two words are asked
// for three clocks before they are needed: in S_Q for the first, in the
// value before for the others):
//
//   t          | 3, 4 before | 0        | 1         | 2        | 3   | 4      | 5
//   asked for  | low, high   |          |           |          | (the next value's)
//   rd_q       |             | low      | high      |          |     |        |
//   mu         |             |          | low half  | all      |     |        |
//   p_..       |             |          |           |          | products     |
//   sum        |             |          |           |          |     | sum    |
//   the list   |             |          |           |          |     |        | <- low, and high a clock later
//
// S_COLOR, two clocks for each part: a product in every second clock, as fast
// as the list takes its two words. The vertex's two colour words are in
// `colour`: red and green from the part's clock 0 on, blue and alpha a clock
// later. (They are asked for four clocks before the vertex begins and the clock
// after: in S_Q for the first, in the vertex before for the others. By then
// the parts that they take the place of have been used.)
//
//   t          | 0        | 1        | 2        | 3        | 4
//   mu         |          | red      | red      | green    | green
//   p_..       |          |          | red      | red      | green
//   sum        |          |          |          | red      | red
//   the list   |          |          |          |          | <- low, and high a clock later
//
// So a part's words are on their way for three clocks more, and where they go
// goes along in `c1` to `c3`. S_UV's first word comes later than the last of
// them: it can begin at once.
//
// A word for the list is written in the clock in which `wr` is high. `done`
// comes after the last one, never with it. 24 clocks with depth only, 6
// more with colours, 12 more with u and v, 12 more with u2 and v2; in
// perspective 38 more than that (62 with two textures) and one for each bit
// that a 1/w is moved, which is the difference of the largest exponent and the
// smallest: most often 0 or 1, and 31 at the most. Colour in
// perspective: 12 more, 18 with alpha, and without texture 29 or 35 more, and
// the bits that 1/w is moved.
//
// `indices` and the mode's six bits are held from `go` to `done`.
module rast_prim_assembly #(
    parameter int unsigned IW = 8          // an index has this many bits
) (
    input  logic            clk,
    input  logic            rst,           // synchronous, active high

    input  logic            go,            // one clock: make the list of these three vertices
    input  logic [3*IW-1:0] indices,       // their indices, the first that came lowest
    input  logic            shade,
    input  logic            with_alpha,    // vertex alpha,
    input  logic            persp_color,   //   and colour in perspective: the first counts only with the second,
                                           //   and that only with `shade` and `persp`
    input  logic            texture,
    input  logic            persp,
    input  logic            two,           // two textures: counts only with `texture`

    output logic [IW+3:0]   rd_at,         // the vertex buffer: a vertex's index, and the word within it
                                           //   (from a register)
    input  logic [15:0]     rd_data,       // that word, a clock later

    output logic            wr,            // a word for the list
    output logic [6:0]      wr_at,         // its place
    output logic [15:0]     wr_data,
    output logic            done,          // one clock
    output logic            swapped        // with `done`, and until the next `go`: the three from top
                                           //   to bottom have the other winding than in index order
);
    localparam logic [6:0] P_Z = 7'd19, P_RGB = 7'd25, P_U = 7'd43, P_V = 7'd49, P_Q = 7'd55,
                           P_U2 = 7'd62, P_V2 = 7'd68,
                           P_G = 7'd31, P_B = 7'd37, P_A = 7'd74;
    localparam logic [3:0] V_Z = 4'd2, V_RG = 4'd3, V_B = 4'd4, V_U = 4'd5, V_V = 4'd7, V_V_HIGH = 4'd8, V_W = 4'd9,
                           V_U2 = 4'd11, V_V2 = 4'd13, V_V2_HIGH = 4'd14;

    typedef enum logic [3:0] {
        S_IDLE, S_KEYS, S_COMPARE, S_ORDER, S_COPY, S_DRAIN, S_W, S_SCALE, S_Q, S_COLOR, S_UV, S_END
    } state_t;

    state_t     state;
    logic [1:0] k;        // which vertex, from the top (S_COPY, S_Q, S_COLOR, S_UV)
    logic [3:0] t;        // the step within a state; in S_COPY the word of the vertex
    logic [1:0] part;     // S_UV: which of the vertex's values: u, v, u2, v2
    logic [4:0] n;        // S_SCALE: how many bits a 1/w has been moved

    // A vertex's place in the order: y above x, both with their sign bit
    // turned over, so that comparing them as numbers without a sign gives
    // the order of the signed ones.
    logic [2:0][31:0] key;
    logic             lt10, lt20, lt21;     // the second is before the first, the third before the first, ...
    logic [2:0][1:0]  order;                // which of the three, as they came, is top, middle, bottom

    logic [2:0][31:0]   q;                  // the mantissas of 1/w, then Q, top to bottom
    logic [2:0][7:0]    exponent;           //   the exponents,
    logic [7:0]         most;               //   and the largest
    wire  [2:0]         smaller = {exponent[2] != most, exponent[1] != most, exponent[0] != most};
    logic signed [31:0] mu;                 // u, v, u2 or v2 of the vertex at hand, or a part of its colour
    logic        [31:0] colour;             // S_COLOR: the vertex's red, green, alpha, blue: 8 bits each

    wire in_persp = shade && persp && persp_color;     // the colours are made here, and not copied

    // Which word of a vertex S_COPY takes after word `t`, or that there is
    // none: 0, 1, 2; with shading 3, 4; with texture and no perspective 5
    // to 8, and with two textures 11 to 14.
    wire copy_uv = texture && !persp;
    logic       last_word;
    logic [3:0] next_word;

    always_comb begin
        last_word = 1'b0;
        next_word = t + 4'd1;
        if (t == V_Z && (!shade || in_persp)) begin
            next_word = V_U;
            last_word = !copy_uv;
        end
        if (t == V_B && !copy_uv) last_word = 1'b1;
        if (t == V_V_HIGH) begin
            next_word = V_U2;
            last_word = !two;
        end
        if (t == V_V2_HIGH) last_word = 1'b1;
    end

    // The place in the list of the vertex's word `t`.
    logic [6:0] place;
    wire  [6:0] k2 = {4'd0, k, 1'b0};   // two words a vertex

    always_comb begin
        unique case (t)
            4'd0:    place = k2;
            4'd1:    place = k2 + 7'd1;
            4'd2:    place = P_Z + 7'(k);
            4'd3:    place = P_RGB + k2;
            4'd4:    place = P_RGB + k2 + 7'd1;
            4'd5:    place = P_U + k2;
            4'd6:    place = P_U + k2 + 7'd1;
            4'd7:    place = P_V + k2;
            4'd8:    place = P_V + k2 + 7'd1;
            4'd11:   place = P_U2 + k2;
            4'd12:   place = P_U2 + k2 + 7'd1;
            4'd13:   place = P_V2 + k2;
            default: place = P_V2 + k2 + 7'd1;     // 14
        endcase
    end

    // S_UV: the value after the one at hand, the word of a vertex where it
    // begins, and the place in the list for the one at hand.
    wire        last_part = (part == (two ? 2'd3 : 2'd1));
    wire  [1:0] next_part = last_part ? 2'd0 : part + 2'd1;
    logic [3:0] next_from;
    logic [6:0] part_place;

    always_comb begin
        unique case (next_part)
            2'd0:    next_from = V_U;
            2'd1:    next_from = V_V;
            2'd2:    next_from = V_U2;
            default: next_from = V_V2;
        endcase
        unique case (part)
            2'd0:    part_place = P_U;
            2'd1:    part_place = P_V;
            2'd2:    part_place = P_U2;
            default: part_place = P_V2;
        endcase
    end

    // S_COLOR: the part at hand, and its place in the list; and the vertex's
    // last clock. (Alpha is after blue, so that it can be left out.)
    wire [3:0]  color_end = with_alpha ? 4'd7 : 4'd5;
    logic [7:0] color_part;
    logic [6:0] color_place;

    always_comb begin
        unique case (t[2:1])
            2'd0:    {color_part, color_place} = {colour[31:24], P_RGB};
            2'd1:    {color_part, color_place} = {colour[23:16], P_G};
            2'd2:    {color_part, color_place} = {colour[7:0],   P_B};
            default: {color_part, color_place} = {colour[15:8],  P_A};
        endcase
    end

    // Where a product's two words go, on their way beside it.
    typedef struct packed {
        logic       there;
        logic       high;
        logic [6:0] place;
    } color_t;

    color_t c1, c2, c3;

    // ---- the vertex buffer -----------------------------------------------------------
    // What a word is asked for: a half of a vertex's key, of its 1/w, of the
    // u, v, u2 or v2 at hand, of its colour, or a word that goes into the list as it is.
    typedef enum logic [2:0] { A_NONE, A_KEY, A_Q, A_MU, A_COLOR, A_COPY } what_t;

    typedef struct packed {
        what_t      what;
        logic [1:0] k;        // whose: in S_KEYS as they came, afterwards from the top
        logic       high;     // the high half
        logic [6:0] place;    // A_COPY: where in the list
    } ask_t;

    ask_t        ask;         // what is asked for in this clock;
    ask_t        a1, a2, a3;  //   with its address, a clock later, and with the word in `rd_q`
    logic [3:0]  ask_word;    // the word of the vertex
    logic [15:0] rd_q;

    wire [2:0] next_key = t[2:0] + 3'd1;    // S_KEYS: the half of a key after this clock's

    always_comb begin
        ask      = '{what: A_NONE, k: 2'd0, high: t[0], place: place};
        ask_word = {3'd0, t[0]};
        unique case (state)
            // Six halves, one after another, the first with `go`; three
            // clocks more for the last of them.
            S_IDLE: begin
                ask.high = 1'b0;
                ask_word = 4'd0;
                if (go) ask.what = A_KEY;
            end
            S_KEYS: begin
                ask.k    = next_key[2:1];
                ask.high = next_key[0];
                ask_word = {3'd0, next_key[0]};
                if (t < 4'd5) ask.what = A_KEY;
            end
            S_COPY: begin
                ask.what = A_COPY;
                ask.k    = k;
                ask_word = t;
            end
            S_W: begin
                ask_word = V_W + {3'd0, t[0]};
                if (t < 4'd6) begin
                    ask.what = A_Q;
                    ask.k    = t[2:1];
                end
            end
            // While the middle and the bottom vertex's Q are written: the
            // top vertex's u, three clocks before S_UV begins; or its colour,
            // four clocks before S_COLOR does.
            S_Q: if (in_persp) begin
                ask_word = V_RG + {3'd0, t[0]};
                if (k == 2'd1) ask.what = A_COLOR;
            end else begin
                ask.high = (k == 2'd2);
                ask_word = V_U + {3'd0, k == 2'd2};
                if ((k == 2'd1 && t[0]) || (k == 2'd2 && !t[0])) ask.what = A_MU;
            end
            // The next vertex's colour; in the last vertex the top one's u.
            S_COLOR: if (k != 2'd2) begin
                ask.k    = k + 2'd1;
                ask.high = (t == color_end - 4'd2);
                ask_word = V_RG + {3'd0, t == color_end - 4'd2};
                if (t == color_end - 4'd3 || t == color_end - 4'd2) ask.what = A_COLOR;
            end else begin
                ask.high = (t == color_end - 4'd1);
                ask_word = V_U + {3'd0, t == color_end - 4'd1};
                if (texture && (t == color_end - 4'd2 || t == color_end - 4'd1)) ask.what = A_MU;
            end
            // In a value's clocks 3 and 4: the value after it, and after
            // the vertex's last the next vertex's u.
            S_UV: begin
                ask.high = (t == 4'd4);
                ask_word = next_from + {3'd0, t == 4'd4};
                ask.k    = last_part ? k + 2'd1 : k;
                if ((t == 4'd3 || t == 4'd4) && !(last_part && k == 2'd2)) ask.what = A_MU;
            end
            default: ;
        endcase
    end

    wire       as_came = (state == S_IDLE || state == S_KEYS);
    wire [1:0] which   = as_came ? ask.k : order[ask.k];

    // A word for the list: one of the vertex buffer's as it is, or one made
    // here, which is ready in registers a clock before it is written.
    logic        put;
    logic [6:0]  put_at;
    logic [15:0] put_word;

    wire copy = (a3.what == A_COPY);

    assign wr      = put || copy;
    assign wr_at   = copy ? a3.place : put_at;
    assign wr_data = copy ? rd_q : put_word;

    // ---- the product -----------------------------------------------------------------
    // mu (signed) times the vertex's Q (not signed), and the half for
    // rounding. The vertex's Q waits in a register of its own, so that the
    // multiplier blocks take both numbers straight from registers: picked
    // out of the three by `k` on its way in, it was the slowest path of the
    // design in one placement of eight. It is there from the clock after
    // `k` is, before mu is whole, and Q does not change in S_COLOR or S_UV.
    logic [31:0] mq;

    always_ff @(posedge clk) mq <= q[k];

    logic signed [35:0] p_ll, p_lh, p_hl, p_hh;   // mu's low or high half times Q's low or high half
    /* verilator lint_off UNUSEDSIGNAL */
    logic signed [63:0] sum;                      // (of which bits 59 to 28 are the result)
    /* verilator lint_on UNUSEDSIGNAL */

    always_ff @(posedge clk) begin
        p_ll <= $signed({2'b00, mu[15:0]}) * $signed({2'b00, mq[15:0]});
        p_lh <= $signed({2'b00, mu[15:0]}) * $signed({2'b00, mq[31:16]});
        p_hl <= $signed({{2{mu[31]}}, mu[31:16]}) * $signed({2'b00, mq[15:0]});
        p_hh <= $signed({{2{mu[31]}}, mu[31:16]}) * $signed({2'b00, mq[31:16]});
        sum  <= 64'(p_ll) + (64'(p_lh) <<< 16) + (64'(p_hl) <<< 16) + (64'(p_hh) <<< 32) + (64'sd1 <<< 27);
    end

    wire [1:0] rank0 = {1'b0, lt10} + {1'b0, lt20};
    wire [1:0] rank1 = {1'b0, !lt10} + {1'b0, lt21};

    always_ff @(posedge clk) begin
        done <= 1'b0;
        put  <= 1'b0;
        rd_at <= {indices[IW*which +: IW], ask_word};
        rd_q  <= rd_data;
        a1    <= ask;
        a2    <= a1;
        a3    <= a2;
        c1    <= '{there: state == S_COLOR, high: t[0], place: color_place + k2 + {6'd0, t[0]}};
        c2    <= c1;
        c3    <= c2;
        unique case (state)
            S_IDLE: begin
                if (go) begin
                    state <= S_KEYS;
                    k     <= 2'd0;
                    t     <= 4'd0;
                end
            end

            // The addresses (above), and until the last word is in its key.
            S_KEYS: begin
                t <= t + 4'd1;
                if (t == 4'd7) state <= S_COMPARE;
            end

            S_COMPARE: begin
                lt10  <= key[1] < key[0];
                lt20  <= key[2] < key[0];
                lt21  <= key[2] < key[1];
                state <= S_ORDER;
            end

            S_ORDER: begin
                for (int s = 0; s < 3; s++)
                    order[s] <= (rank0 == 2'(s)) ? 2'd0 : (rank1 == 2'(s)) ? 2'd1 : 2'd2;
                swapped <= lt10 ^ lt20 ^ lt21;
                k       <= 2'd0;
                t       <= 4'd0;
                most    <= 8'd0;
                state   <= S_COPY;
            end

            // A word asked for in every clock; it is written three clocks
            // later. 1/w can be asked for meanwhile; anything that writes or
            // ends has to wait two clocks (S_DRAIN).
            S_COPY: begin
                t <= next_word;
                if (last_word) begin
                    t <= 4'd0;
                    k <= k + 2'd1;
                    if (k == 2'd2) begin
                        k     <= 2'd0;
                        state <= (persp && (texture || in_persp)) ? S_W : S_DRAIN;
                    end
                end
            end

            S_DRAIN: begin
                t <= t + 4'd1;
                if (t == 4'd1) state <= S_END;
            end

            // Six halves, and three clocks more for the last of them.
            S_W: begin
                t <= t + 4'd1;
                if (t == 4'd8) begin
                    t     <= 4'd0;
                    n     <= 5'd0;
                    state <= S_SCALE;
                end
            end

            S_SCALE: begin
                if (n == 5'd31 || smaller == 3'd0) begin
                    state <= S_Q;
                end else begin
                    for (int i = 0; i < 3; i++) if (smaller[i]) begin
                        q[i]        <= {1'b0, q[i][31:1]};
                        exponent[i] <= exponent[i] + 8'd1;
                    end
                    n <= n + 5'd1;
                end
            end

            S_Q: begin
                put      <= 1'b1;
                put_at   <= P_Q + k2 + {6'd0, t[0]};
                put_word <= t[0] ? q[k][31:16] : q[k][15:0];
                t        <= t + 4'd1;
                if (t[0]) begin
                    t <= 4'd0;
                    k <= k + 2'd1;
                    if (k == 2'd2) begin
                        k      <= 2'd0;
                        part   <= 2'd0;
                        state  <= in_persp ? S_COLOR : S_UV;
                    end
                end
            end

            S_COLOR: begin
                t <= t + 4'd1;
                if (!t[0]) mu <= {4'd0, color_part, 20'd0};
                if (t == color_end) begin
                    t <= 4'd0;
                    k <= k + 2'd1;
                    if (k == 2'd2) begin
                        k <= 2'd0;
                        if (texture) state <= S_UV;
                        else begin                     // three clocks for the last part's words
                            t     <= 4'd15;
                            state <= S_DRAIN;
                        end
                    end
                end
            end

            S_UV: begin
                t <= t + 4'd1;
                if (t == 4'd4 || t == 4'd5) begin
                    put      <= 1'b1;
                    put_at   <= part_place + k2 + {6'd0, t[0]};
                    put_word <= t[0] ? sum[59:44] : sum[43:28];
                end
                if (t == 4'd5) begin
                    t    <= 4'd0;
                    part <= next_part;
                    if (last_part) begin
                        k <= k + 2'd1;
                        if (k == 2'd2) state <= S_END;
                    end
                end
            end

            S_END: begin
                done  <= 1'b1;
                state <= S_IDLE;
            end

            default: state <= S_IDLE;
        endcase

        // A colour's product (S_UV has none of its own yet).
        if (c3.there) begin
            put      <= 1'b1;
            put_at   <= c3.place;
            put_word <= c3.high ? sum[59:44] : sum[43:28];
        end

        // The word in `rd_q`, to whom it belongs.
        unique case (a3.what)
            A_KEY: begin
                if (a3.high) key[a3.k][31:16] <= {!rd_q[15], rd_q[14:0]};
                else         key[a3.k][15:0]  <= {!rd_q[15], rd_q[14:0]};
            end
            A_Q: begin
                if (a3.high) begin
                    if (rd_q[14:7] == 8'd0) q[a3.k] <= '0;
                    else                    q[a3.k][31:23] <= {2'b01, rd_q[6:0]};
                    exponent[a3.k] <= rd_q[14:7];
                    if (rd_q[14:7] > most) most <= rd_q[14:7];
                end else begin
                    q[a3.k][22:0] <= {rd_q, 7'd0};
                end
            end
            A_MU: begin
                if (a3.high) mu[31:16] <= rd_q;
                else         mu[15:0]  <= rd_q;
            end
            A_COLOR: begin
                if (a3.high) colour[15:0]  <= rd_q;
                else         colour[31:16] <= rd_q;
            end
            default: ;
        endcase

        if (rst) begin
            state   <= S_IDLE;
            done    <= 1'b0;
            put     <= 1'b0;
            a1.what <= A_NONE;
            a2.what <= A_NONE;
            a3.what <= A_NONE;
            {c1.there, c2.there, c3.there} <= 3'b000;
        end
    end

    // The promise of whoever uses this: no `go` while a list is being made.
    promise not_go_while_busy (.clk, .rst, .kept(!(go && state != S_IDLE)));
endmodule
