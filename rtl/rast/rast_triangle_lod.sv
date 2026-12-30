// The triangle LOD, for choosing mip levels: the log2 of how many texels a
// step of one pixel crosses at a triangle's middle, in sixteenths of a level.
// The engine adjusts it for each pixel's distance (rtl/rast/rast_persp.sv).
//
// What comes out is defined by `triangle_lod_word` in
// sim/models/raster_model.py, bit for bit; docs/triangle-setup.md says why it
// is these sums. In short, with S, T and Q at the vertices a, b, c, for
// each pair (i, j) of (a, b), (b, c), (c, a) with k the third:
//
//   m = S_i * Q_j - S_j * Q_i        in full; 0 if it can be all rounding:
//                                    if |m| is (Q_i + Q_j + 1) / 2 or less
//   n = the sum over the pairs of m * (y_i + y_j - 2 * y_k)
//
// the same with T in place of S, and with x in place of y: six m and four n.
// All m are moved right by the same number of places, so that the largest has
// 17 bits and a sign, before they are multiplied; and so are all n. Then
//
//   most = the larger of the two sums of two n squared (y's two; x's two)
//   LOD  = 1/2 log2(most) + the places moved - log2(area) + a constant
//
// and half a level (to round to the nearest one) and the LOD bias are added.
//
// How. S, T and Q go into two small memories here as primitive assembly makes them. The
// rest runs beside edge setup, which takes longer, so there is time to do
// one thing after another with one of each: one multiplier of 18 by 18 bits,
// one adder behind it, one shifter, one search for the first 1.
//
//   state     clocks  what
//   MUL       54      48 products of 16 by 16 bits, eight an m
//   NORM_M    3       how far to move the m
//   SUMS      21      12 products, three an n; each m through the shifter first
//   NORM_N    3       how far to move the n
//   SQUARE    13      4 products
//   LOGS      16      log2 of `most`, then of the area
//   ADD       3       the sum
//
// There are two of these units: one for the texture and, with ST_AT 62, one for
// the second texture, whose S and T come later in the list. Q is the same for both.
//
// 114 clocks from `go` to `wr`. Edge setup takes 148 for a triangle that is
// drawn (109 if a short edge has no rows), and attribute setup comes after it.
//
// A product's way: the multiplier's inputs (`ma`, `mb`), its product (`p`),
// the sum (`acc`), and a finished sum in `held` for two clocks: in the
// first it is looked at, in the second it is stored. `ctl` goes with it.
module rast_triangle_lod #(
    parameter logic [6:0] ST_AT = 7'd43      // S's first place in the list; S and T are 12 words from there
) (
    input  logic        clk,
    input  logic        rst,       // synchronous, active high

    // The vertices' words, as primitive assembly makes them; places ST_AT to ST_AT + 11 and 55 to 60 are
    // kept, in one of two halves: the next triangle's come while this one's are
    // read. This one's are all there in the clock of `go`, and none comes for its half
    // from then to `wr`.
    input  logic        vert_we,
    input  logic        vert_half,
    input  logic [6:0]  vert_at,
    input  logic [15:0] vert_word,
    input  logic        half,      // the half of the triangle at work, from `go` to `wr`

    input  logic        go,        // one clock: the triangle's words are complete. Begins anew if it is at work
    input  logic        stop,      // one clock: the triangle is not drawn after all. No `wr` comes

    // All of these stay as they are from the clock after `go` to `wr`.
    input  logic        persp,     // the list has Q; without, it is 2**28
    input  logic        nearest,   // add half a level
    input  logic signed [11:0] bias,      // the LOD bias, in sixteenths
    input  logic [95:0] verts,     // a.x, a.y, b.x, b.y, c.x, c.y (a.x lowest)
    input  logic [31:0] area,      // above 0; it need not be there before the LOGS

    output logic        busy,
    output logic        wr,        // one clock: the triangle LOD is there
    output logic [15:0] word
);
    // (sim/models/raster_model.py, LOD_CONSTANT, and 16 to round.)
    localparam logic signed [17:0] CONSTANT = -18'sd24408 + 18'sd16;

    typedef enum logic [2:0] {IDLE, MUL, NORM_M, SUMS, NORM_N, SQUARE, LOGS, ADD} state_t;
    state_t     state;
    logic [5:0] n;             // clocks in this state

    assign busy = state != IDLE;

    // ---- S, T and Q ------------------------------------------------------------------------
    // Place 2 * vertex + (0 the low 16 bits, 1 the high ones), T's 6 further on; and the two triangles' halves.
    (* ram_style = "distributed" *) logic [15:0] st_mem [32];
    (* ram_style = "distributed" *) logic [15:0] q_mem  [16];
    logic [15:0] in_word;
    logic        in_st, in_q, in_half;
    logic [3:0]  in_at;

    always_ff @(posedge clk) begin
        in_word <= vert_word;
        in_half <= vert_half;
        in_st   <= vert_we && vert_at >= ST_AT && vert_at < ST_AT + 7'd12;
        in_q    <= vert_we && vert_at >= 7'd55 && vert_at < 7'd61;
        in_at   <= (vert_at >= 7'd55 && vert_at < 7'd61) ? 4'(vert_at - 7'd55) : 4'(vert_at - ST_AT);
        if (in_st) st_mem[{in_half, in_at}]     <= in_word;
        if (in_q)  q_mem[{in_half, in_at[2:0]}] <= in_word;
    end

    // ---- which product ------------------------------------------------------------------------
    typedef struct packed {
        logic       valid;
        logic       first;     // of its sum
        logic       last;
        logic       minus;     // taken off
        logic [1:0] up;        // moved up by so many times 16
        logic       q_too;     // its Q half is added to the sum of the two Q,
        logic       q_up;      //   and is the upper half
    } ctl_t;

    // The pair, of an m or of one that goes into an n.
    logic [1:0] pair;
    logic       part;          // 0 S, 1 T
    logic       axis;          // 0 y (a step to the right), 1 x

    function automatic logic [1:0] first_of(input logic [1:0] p);    // i
        return p;
    endfunction
    function automatic logic [1:0] second_of(input logic [1:0] p);   // j
        return p == 2'd2 ? 2'd0 : p + 2'd1;
    endfunction
    function automatic logic [1:0] third_of(input logic [1:0] p);    // k
        return p == 2'd0 ? 2'd2 : p - 2'd1;
    endfunction

    wire        term  = n[2];                 // MUL: S_i * Q_j, then S_j * Q_i;
    wire        st_up = n[1];                 //   the halves of each
    wire        q_up  = n[0];
    wire [1:0]  st_vertex = term ? second_of(pair) : first_of(pair);
    wire [1:0]  q_vertex  = term ? first_of(pair)  : second_of(pair);
    wire [3:0]  st_place  = {1'b0, st_vertex, st_up} + (part ? 4'd6 : 4'd0);
    wire [15:0] st_half   = st_mem[{half, st_place}];
    wire [15:0] q_half    = persp ? q_mem[{half, q_vertex, q_up}] : q_up ? 16'h1000 : 16'h0000;

    ctl_t       mul_ctl;       // MUL's, for the multiplier's inputs of the next clock
    ctl_t       late_ctl;      // SUMS' and SQUARE's: the shifter comes first
    ctl_t [2:0] shift_ctl;
    ctl_t       ctl_m, ctl_p;                // what is in `ma` and `mb`; in `p`
    logic       acc_done;                    // `acc` is a finished sum

    always_comb begin
        mul_ctl = '{valid: state == MUL && n < 6'd48, first: n[2:0] == 3'd0, last: n[2:0] == 3'd7, minus: term,
                    up: 2'(st_up) + 2'(q_up), q_too: !st_up, q_up: q_up};
        late_ctl = '0;
        if (state == SUMS) begin
            late_ctl.valid = n < 6'd12;
            late_ctl.first = pair == 2'd0;
            late_ctl.last  = pair == 2'd2;
        end else begin
            late_ctl.valid = state == SQUARE && n < 6'd4;
            late_ctl.first = !n[0];
            late_ctl.last  = n[0];
        end
    end

    // ---- the six m, then the four n ---------------------------------------------------------
    // m at 0 to 5, n at 8 to 11.
    (* ram_style = "distributed" *) logic signed [64:0] sums [16];
    logic [3:0]  sum_at;       // where the next one goes
    wire  [3:0]  sum_rd = (state == SQUARE) ? {2'b10, n[1:0]} : {2'b00, pair} + (part ? 4'd3 : 4'd0);

    // ---- the shifter -------------------------------------------------------------------------
    // To the right by `amount`, 0 to 47, in three steps; 18 bits come out.
    logic        [5:0]  amount;
    logic signed [64:0] sh_in;
    logic signed [32:0] sh_16;       // moved by 0, 16 or 32
    logic signed [20:0] sh_4;        //   and by 0, 4, 8 or 12
    wire  signed [17:0] shifted = 18'(sh_4 >>> amount[1:0]);

    // ---- the search for the first 1 -----------------------------------------------------------
    logic [63:0] mag;          // the numbers (or, below 0, their complement) ORed together
    logic [1:0]  lz_group;     // the highest 16 bits with a 1
    logic [15:0] lz_bits;
    logic [5:0]  top;          // the place of the first 1; 0 if there is none

    function automatic logic [3:0] top_of(input logic [15:0] x);
        top_of = 4'd0;
        for (int i = 1; i < 16; i++) if (x[i]) top_of = 4'(i);
    endfunction

    // ---- the weights -----------------------------------------------------------------------------
    function automatic logic signed [15:0] position(input logic [1:0] vertex, input logic y);
        return verts[16 * {vertex, y} +: 16];
    endfunction
    logic signed [16:0] two_of;                // y_i + y_j
    logic signed [15:0] third;                 // y_k
    logic signed [17:0] weight, weight_q;      // y_i + y_j - 2 * y_k: at most 131070 either way

    // ---- the multiplier and the sum --------------------------------------------------------------
    logic signed [17:0] ma, mb;
    logic signed [35:0] p;
    logic        [15:0] mb_q;                  // the Q half that is in `p`
    logic signed [64:0] acc, held;
    logic        [32:0] q_acc;                 // Q_i + Q_j + 1
    logic        [31:0] q_held;                //   half of that
    logic               look, store;           // `held` is new; and a clock later
    logic               rounding;              // `held` is an m that can be all rounding (or 0)

    wire signed [64:0] moved  = (ctl_p.up == 2'd0) ? 65'(p) : (ctl_p.up == 2'd1) ? 65'(p) <<< 16 : 65'(p) <<< 32;
    wire        [63:0] size   = held[63:0] ^ {64{held[64]}};     // |held|, less 1 if it is below 0
    wire signed [64:0] kept   = rounding ? '0 : held;

    logic        [35:0] most;
    logic               second;                // the first of the two sums of squares is in `most`

    // ---- the logarithms ------------------------------------------------------------------------------
    // How much log2(1 + f) is above f, in 1/256, by the upper 5 bits of f.
    function automatic logic [4:0] log2_more(input logic [4:0] f);
        unique case (f)
            5'd0:  return 5'd2;   5'd1:  return 5'd5;   5'd2:  return 5'd8;   5'd3:  return 5'd10;
            5'd4:  return 5'd13;  5'd5:  return 5'd15;  5'd6:  return 5'd16;  5'd7:  return 5'd18;
            5'd8:  return 5'd19;  5'd9:  return 5'd20;  5'd10: return 5'd21;  5'd11: return 5'd21;
            5'd12: return 5'd22;  5'd13: return 5'd22;  5'd14: return 5'd22;  5'd15: return 5'd22;
            5'd16: return 5'd22;  5'd17: return 5'd21;  5'd18: return 5'd21;  5'd19: return 5'd20;
            5'd20: return 5'd19;  5'd21: return 5'd18;  5'd22: return 5'd17;  5'd23: return 5'd15;
            5'd24: return 5'd14;  5'd25: return 5'd12;  5'd26: return 5'd11;  5'd27: return 5'd9;
            5'd28: return 5'd7;   5'd29: return 5'd5;   5'd30: return 5'd3;   default: return 5'd1;
        endcase
    endfunction

    logic [6:0]  places;       // the places moved, of m and of n together
    logic [5:0]  whole;        // log2, its whole part,
    logic [7:0]  fraction;     //   and the 8 bits below the first 1
    logic [14:0] log2;         //   and all of it, in 1/256
    logic signed [17:0] lod;   // in 1/512
    logic signed [15:0] sixteenths;

    always_ff @(posedge clk) begin
        // The multiplier and what is behind it, in every clock.
        if (state == MUL) begin
            ma <= {{2{st_half[15] && st_up}}, st_half};      // S's and T's upper halves have the sign
            mb <= {2'b00, q_half};
        end else begin
            ma <= shifted;
            mb <= (state == SQUARE) ? shifted : weight_q;
        end
        p    <= ma * mb;
        mb_q <= mb[15:0];
        if (ctl_p.valid) begin
            acc   <= (ctl_p.first ? '0 : acc) + (moved ^ {65{ctl_p.minus}}) + 65'(ctl_p.minus);
            q_acc <= (ctl_p.first ? 33'd1 : q_acc)
                   + (!ctl_p.q_too ? 33'd0 : ctl_p.q_up ? {1'b0, mb_q, 16'd0} : {17'd0, mb_q});
        end
        if (acc_done) begin
            held   <= acc;
            q_held <= q_acc[32:1];
        end
        rounding <= size[63:33] == '0 && {1'b0, size[32:0]} + 34'(held[64]) <= {2'b00, q_held};

        // The shifter.
        sh_16 <= amount[5] ? sh_in[64:32] : amount[4] ? sh_in[48:16] : sh_in[32:0];
        sh_4  <= 21'(sh_16 >>> {amount[3:2], 2'b00});

        // The search.
        lz_group <= |mag[63:48] ? 2'd3 : |mag[47:32] ? 2'd2 : |mag[31:16] ? 2'd1 : 2'd0;
        lz_bits  <= |mag[63:48] ? mag[63:48] : |mag[47:32] ? mag[47:32] : |mag[31:16] ? mag[31:16] : mag[15:0];
        top      <= {lz_group, top_of(lz_bits)};

        // The weights.
        two_of   <= 17'(position(first_of(pair), !axis)) + 17'(position(second_of(pair), !axis));
        third    <= position(third_of(pair), !axis);
        weight   <= 18'(two_of) - 18'(signed'({third, 1'b0}));
        weight_q <= weight;

        if (store && state != SQUARE) sums[sum_at] <= kept;
        sh_in <= (state == LOGS) ? {1'b0, mag} : sums[sum_rd];
    end

    always_ff @(posedge clk) begin
        wr    <= 1'b0;
        n     <= n + 6'd1;

        shift_ctl <= {shift_ctl[1:0], late_ctl};
        ctl_m     <= (state == MUL) ? mul_ctl : shift_ctl[2];
        ctl_p     <= ctl_m;
        acc_done  <= ctl_p.valid && ctl_p.last;
        look      <= acc_done;
        store     <= look;

        if (store) begin
            sum_at <= sum_at + 4'd1;
            if (state != SQUARE) mag <= mag | (rounding ? '0 : size);
            else begin
                second <= 1'b1;
                if (!second || held[35:0] > most) most <= held[35:0];
            end
        end

        // The next pair, S or T, y or x.
        if ((state == MUL && n[2:0] == 3'd7) || state == SUMS) begin
            pair <= second_of(pair);
            if (pair == 2'd2) begin
                part <= !part;
                if (part) axis <= !axis;
            end
        end

        unique case (state)
            IDLE: n <= '0;
            MUL:    if (n == 6'd53) {state, n} <= {NORM_M, 6'd0};
            SUMS:   if (n == 6'd20) {state, n} <= {NORM_N, 6'd0};
            NORM_M, NORM_N: if (n == 6'd2) begin
                // Moved so that the first 1 is at place 16 or below.
                amount <= (top > 6'd16) ? top - 6'd16 : 6'd0;
                places <= places + 7'((top > 6'd16) ? top - 6'd16 : 6'd0);
                mag    <= '0;
                sum_at <= 4'd8;
                {pair, part, axis, second} <= '0;
                state  <= (state == NORM_M) ? SUMS : SQUARE;
                n      <= '0;
            end
            SQUARE: if (n == 6'd12) {state, n} <= {LOGS, 6'd0};
            LOGS: begin
                // Eight clocks for each of the two. The number goes in 16 places up,
                // so that there are 8 bits below its first 1 whatever it is.
                if (n[2:0] == 3'd0) mag <= n[3] ? {16'd0, area, 16'd0} : {12'd0, most, 16'd0};
                if (n[2:0] == 3'd3) begin
                    amount <= top - 6'd8;
                    whole  <= top - 6'd16;
                end
                if (n[2:0] == 3'd6) fraction <= shifted[7:0];
                if (n[2:0] == 3'd7) log2 <= {1'b0, whole, fraction} + 15'(log2_more(fraction[7:3]));
                if (n == 6'd7) lod <= CONSTANT + signed'({2'b00, places, 9'd0});
                if (n == 6'd8) lod <= lod + 18'(signed'({1'b0, log2}));
                if (n == 6'd15) {state, n} <= {ADD, 6'd0};
            end
            default: begin                                    // ADD
                if (n == 6'd0) lod <= lod - 18'(signed'({1'b0, log2, 1'b0}));
                if (n == 6'd1) sixteenths <= 16'(lod >>> 5) + (nearest ? 16'sd8 : 16'sd0);
                if (n == 6'd2) begin
                    word  <= (most == '0) ? 16'h8000 : sixteenths + 16'(bias);
                    wr    <= 1'b1;
                    state <= IDLE;
                end
            end
        endcase

        if (go) begin
            state  <= MUL;
            n      <= '0;
            mag    <= '0;
            places <= '0;
            sum_at <= '0;
            {pair, part, axis} <= '0;
        end
        if (rst || stop) state <= IDLE;
        if (rst || stop || go) begin
            wr        <= 1'b0;             // (the triangle before may be just done: its word is not this one's)
            shift_ctl <= '0;
            {ctl_m, ctl_p} <= '0;
            {acc_done, look, store} <= '0;
        end
    end
endmodule
