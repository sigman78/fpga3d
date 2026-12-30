// Edge setup, a triangle's edge parameters from its three vertex positions:
// parameter words 0 to 18 of the rasteriser's list, worked out from the
// vertices' x and y.
//
// What comes out is defined by `edge_setup_words` in sim/models/raster_model.py,
// word for word; docs/triangle-setup.md says why it is these sums. In short,
// with a, b, c the vertices from top to bottom, in sixteenths of a pixel:
//
//   first row of a y   (y + 7) >> 4
//   top, bottom        first row of a.y, not above row 0; of c.y, not below
//                      the surface's last
//   middle             first row of b.y, held between the two
//   direction          the sign of  (b.x - a.x) * (c.y - a.y)
//                                 - (c.x - a.x) * (b.y - a.y)
//   an edge from P down to Q, in its first row `row`:
//       p        = (P.x - 8) * dy + dx * (16 * row + 8 - P.y) + 16 * dy - 1
//       x, e     = quotient and remainder of (p >> 4) by dy
//       step, n  = quotient and remainder of dx by dy
//       d        = dy
//
// Rejected (`reject`) if the vertices are not in order (a.y <= b.y <= c.y),
// if top >= bottom, or if the direction's sum is 0. Then no word is
// written.
//
// Culled, which also ends with `reject` and no word written: with `cull`,
// if the direction (`left`) comes out as `cull_left`. That is back-face
// culling, decided here because here is where the triangle's winding is
// first known, ten clocks after `go`: nothing of the edges is worked out
// for a triangle that is not wanted. (The winding of the three as they are
// here; whoever sorted them says in `cull_left` which one that makes
// unwanted.)
//
// How. One thing after another, which is small and makes this the longest
// part of a small triangle's setup (docs/performance.md): one multiplier,
// one divider (rtl/common/div_serial.sv), one sum. Four jobs, and each is
// "two products added up": the direction's sum, then the three edges' p.
//
//   S_ROWS1..3   top, bottom, middle; in order? any rows?
//   job 0        the direction's sum: S_MUL1, S_MUL2, S_ADD1, S_ADD2, then
//                S_AREA (0: degenerate, rejected) and S_HEAD (words 0 to 3)
//   jobs 1..3    the long edge, the first short one, the second:
//                S_JOB        the edge's ends, its dx and dy
//                S_MUL1..ADD2 p
//                S_DIV_X, S_WAIT_X, S_PUT_E         x and e
//                S_WAIT_STEP, S_PUT_N, S_PUT_D      step, n and d
//                or, for an edge without rows, S_ZEROS: five words of 0
//   S_END        `done`
//
// The multiplier takes its two numbers in one clock and has the product two
// clocks later:
//
//   state   | MUL1          | MUL2          | ADD1          | ADD2
//   ma, mb  | <- first pair | <- second     |               |
//   mp      |               |               | first product | second
//   sum     | <- first term |               | + mp          | +/- mp
//
// The divisions. p and dx can be negative, and what is wanted is the
// quotient rounded down. dy * 65536 is added to the dividend first: that
// makes it positive, and changes the quotient by 65536, which the 16 bits
// that are kept do not see. The divider wants the quotient to fit 17 bits,
// that is, the true quotient from -65536 to 65535. It does: x is the edge's
// place in a row whose centre is between the edge's two ends in y (an edge
// is worked out only if it has rows), so it is between the ends in x, within
// 2049 pixels of 0; and dx is at most 65535 either way and dy at least 1.
// (The divider checks this in simulation with every division; it is not
// proved.)
//
// About 150 clocks for a triangle. A word is written in the clock in which
// `wr` is high; `done` comes after the last one, never with it.
//
// For attribute setup (rtl/rast/rast_attr_setup.sv), which comes after this
// one and needs the same triangle: the vertex positions as kept here, and
// what was worked out on the way and is in no word of the list, or not all
// of it (the direction's sum; the long edge's step, of which word 5 has the
// lower 16 bits of 17). The direction's sum is there long before `done`,
// and `area_known` says when: attribute setup makes its reciprocal of it
// while the edges are worked out here.
module rast_edge_setup (
    input  logic        clk,
    input  logic        rst,       // synchronous, active high

    input  logic        go,        // one clock: work these vertices out
    input  logic [95:0] verts,     // list words 0 to 5: a.x, a.y, b.x, b.y, c.x, c.y (a.x lowest)
    input  logic [10:0] height,    // of the surface: at most 1024
    input  logic        cull,      // with `go`: back-face culling for this triangle,
    input  logic        cull_left, //   and the `left` that is not wanted

    output logic        busy,      // from the clock after `go` to the clock before `done`
    output logic        wr,        // a word for the list
    output logic [4:0]  wr_at,     // its place, 0 to 18
    output logic [15:0] wr_data,
    output logic        done,      // one clock
    output logic        reject,    // with `done`, and until the next `go`: the triangle is rejected or culled

    output logic        area_known, // one clock: `area` and `left` are there from this clock on, and the
                                    //   triangle is not rejected for its vertices being on one line, nor culled

    // With a `done` without `reject`, and until the next `go`:
    output logic [95:0]        verts_q,    // the vertex positions as they were at `go`
    output logic [31:0]        area,       // the direction's sum without its sign: above 0 (from `area_known` on)
    output logic               left,       // its sign: the long edge is the right one (word 0)
    output logic [10:0]        top_row,    // word 1
    output logic signed [15:0] long_x,     // the long edge in the top row: its x (word 4),
    output logic signed [16:0] long_step   //   and its whole step per row: -65535 to 65535
);
    typedef enum logic [4:0] {
        S_IDLE,
        S_ROWS1, S_ROWS2, S_ROWS3,
        S_JOB,
        S_MUL1, S_MUL2, S_ADD1, S_ADD2,
        S_AREA, S_HEAD,
        S_DIV_X, S_WAIT_X, S_PUT_E, S_WAIT_STEP, S_PUT_N, S_PUT_D,
        S_ZEROS,
        S_END
    } state_t;

    state_t      state;
    logic [1:0]  job;      // 0 the direction's sum; 1 the long edge, 2 and 3 the short ones
    logic [2:0]  k;        // counts words written in a row

    assign busy = state != S_IDLE;

    // ---- the vertex positions, as they were at `go` ------------------------------------
    logic signed [15:0] ax, ay, bx, by, cx, cy;
    logic        [10:0] rows_max;
    logic               cull_q, cull_left_q;     // as they were at `go`

    // ---- rows ------------------------------------------------------------------------
    // The first row whose centre is at or below y: -2048 to 2048.
    function automatic logic signed [12:0] first_row(input logic signed [15:0] y);
        /* verilator lint_off UNUSEDSIGNAL */
        logic signed [16:0] plus_7;
        /* verilator lint_on UNUSEDSIGNAL */
        plus_7 = 17'(y) + 17'sd7;
        return plus_7[16:4];
    endfunction

    logic signed [12:0] top, bottom, middle;   // rows; if there is something to draw: 0 <= top <= middle <= bottom <= 1024
    logic signed [12:0] b_row;                 // b's first row, before it is held between top and bottom
    logic               in_order;

    assign verts_q    = {cy, cx, by, bx, ay, ax};
    assign top_row = top[10:0];

    wire signed [12:0] last_row = 13'({2'b00, rows_max});

    // ---- an edge's ends --------------------------------------------------------------
    logic signed [15:0] px, py;   // its upper end
    logic signed [17:0] dx;       // its extent: -65535 to 65535,
    logic        [15:0] dy;       // and 1 to 65535 for an edge with rows
    logic        [10:0] row;      // its first row
    logic        [4:0]  base;     // the place of its five words

    // Which edge a job is: from a to c, from a to b, from b to c.
    wire signed [15:0] from_x = job == 2'd3 ? bx : ax;
    wire signed [15:0] from_y = job == 2'd3 ? by : ay;
    wire signed [15:0] to_x   = job == 2'd2 ? bx : cx;
    wire signed [15:0] to_y   = job == 2'd2 ? by : cy;
    wire               has_rows = job == 2'd2 ? middle != top : job == 2'd3 ? bottom != middle : 1'b1;

    /* verilator lint_off UNUSEDSIGNAL */
    wire signed [16:0] to_y_less = 17'(to_y) - 17'(from_y);   // not negative for vertices in order: 16 bits
    /* verilator lint_on UNUSEDSIGNAL */

    // ---- the multiplier and the sum ------------------------------------------------------
    logic signed [17:0] ma, mb;
    logic signed [35:0] mp;       // ma * mb, a clock after they are there
    logic signed [35:0] sum;

    always_ff @(posedge clk) mp <= ma * mb;

    // The two pairs of a job. Job 0: (b.x - a.x, c.y - a.y) and (c.x - a.x,
    // b.y - a.y). An edge: (P.x - 8, dy) and (dx, 16 * row + 8 - P.y); the
    // last is 1 to 49144 for an edge with rows.
    wire signed [17:0] pair1_a = job == 2'd0 ? 18'(bx) - 18'(ax) : 18'(px) - 18'sd8;
    wire signed [17:0] pair1_b = job == 2'd0 ? 18'(cy) - 18'(ay) : 18'({2'b00, dy});
    wire signed [17:0] pair2_a = job == 2'd0 ? 18'(cx) - 18'(ax) : dx;
    wire signed [17:0] pair2_b = job == 2'd0 ? 18'(by) - 18'(ay) : 18'({3'b000, row, 4'b1000}) - 18'(py);

    // What an edge's sum starts from: 16 * dy - 1.
    wire signed [35:0] first_term = job == 2'd0 ? 36'sd0 : 36'({16'd0, dy, 4'b0000}) - 36'sd1;

    // ---- the divider -----------------------------------------------------------------
    // Both dividends with dy * 65536 added: 0 to dy * 131072 - 1, 33 bits.
    wire [32:0] dy_high    = {1'b0, dy, 16'h0000};
    wire [32:0] dividend_x = {sum[35], sum[35:4]} + dy_high;  // p >> 4, rounded down, with its sign
    wire [32:0] dividend_s = 33'(dx) + dy_high;

    logic        div_start, div_done;
    /* verilator lint_off UNUSEDSIGNAL */
    logic        div_busy;
    /* verilator lint_on UNUSEDSIGNAL */
    logic [16:0] div_q;           // bit 16 is what the added dy * 65536 made of the sign: not in the list's word
    logic [15:0] div_r;

    assign div_start = state == S_DIV_X || state == S_PUT_E;

    div_serial #(.QW(17), .DW(16)) u_div (
        .clk,
        .rst,
        .start    (div_start),
        .skip     (1'b0),
        .dividend (state == S_DIV_X ? dividend_x : dividend_s),
        .divisor  (dy),
        .busy     (div_busy),
        .done     (div_done),
        .quotient (div_q),
        .remainder(div_r)
    );

    // ---- one thing after another ---------------------------------------------------------
    // After an edge's five words: the next edge, or the end.
    task automatic next_job;
        if (job == 2'd3) state <= S_END;
        else begin
            job   <= job + 2'd1;
            state <= S_JOB;
        end
    endtask

    task automatic put(input logic [4:0] at, input logic [15:0] data);
        wr      <= 1'b1;
        wr_at   <= at;
        wr_data <= data;
    endtask

    // In S_AREA: the sum's sign is the direction, and with culling the one
    // that is not wanted ends the triangle here.
    wire unwanted = cull_q && sum[35] == cull_left_q;

    always_ff @(posedge clk) begin
        wr   <= 1'b0;
        done <= 1'b0;
        area_known <= state == S_AREA && sum != 36'sd0 && !unwanted && !rst;

        unique case (state)
            S_IDLE: if (go) begin
                {cy, cx, by, bx, ay, ax} <= verts;
                rows_max <= height;
                cull_q      <= cull;
                cull_left_q <= cull_left;
                state    <= S_ROWS1;
            end

            // top and bottom, each held to the surface; b's row; the order.
            S_ROWS1: begin
                top      <= first_row(ay) < 13'sd0   ? 13'sd0   : first_row(ay);
                bottom   <= first_row(cy) > last_row ? last_row : first_row(cy);
                b_row    <= first_row(by);
                in_order <= ay <= by && by <= cy;
                state    <= S_ROWS2;
            end
            S_ROWS2: begin
                middle <= b_row < top ? top : b_row > bottom ? bottom : b_row;
                state  <= S_ROWS3;
            end
            S_ROWS3: begin
                reject <= !in_order || top >= bottom;
                job  <= 2'd0;
                state <= !in_order || top >= bottom ? S_END : S_MUL1;
            end

            // An edge: its ends. One without rows gets five words of 0.
            S_JOB: begin
                px   <= from_x;
                py   <= from_y;
                dx   <= 18'(to_x) - 18'(from_x);
                dy   <= to_y_less[15:0];
                row  <= job == 2'd3 ? middle[10:0] : top[10:0];
                base <= job == 2'd1 ? 5'd4 : job == 2'd2 ? 5'd9 : 5'd14;
                k    <= 3'd0;
                state <= has_rows ? S_MUL1 : S_ZEROS;
            end

            // Two products, added up.
            S_MUL1: begin
                ma    <= pair1_a;
                mb    <= pair1_b;
                sum   <= first_term;
                state <= S_MUL2;
            end
            S_MUL2: begin
                ma    <= pair2_a;
                mb    <= pair2_b;
                state <= S_ADD1;
            end
            S_ADD1: begin
                sum   <= sum + mp;
                state <= S_ADD2;
            end
            S_ADD2: begin
                sum   <= job == 2'd0 ? sum - mp : sum + mp;
                state <= job == 2'd0 ? S_AREA : S_DIV_X;
            end

            // Job 0's sum: its sign is the direction; 0 is three vertices on one line (degenerate).
            // (The sum is the long side c - a against b's distance from it:
            // at most 65535 * 65535 either way, so 32 bits without the sign.)
            S_AREA: begin
                left  <= sum[35];
                area  <= sum[35] ? 32'(36'sd0 - sum) : sum[31:0];
                reject  <= sum == 36'sd0 || unwanted;
                k     <= 3'd0;
                state <= sum == 36'sd0 || unwanted ? S_END : S_HEAD;
            end
            S_HEAD: begin
                unique case (k[1:0])
                    2'd0: put(5'd0, {15'd0, left});
                    2'd1: put(5'd1, 16'(top[10:0]));
                    2'd2: put(5'd2, 16'(middle[10:0] - top[10:0]));
                    2'd3: put(5'd3, 16'(bottom[10:0] - middle[10:0]));
                endcase
                k <= k + 3'd1;
                if (k == 3'd3) begin
                    job   <= 2'd1;
                    state <= S_JOB;
                end
            end

            // An edge's sum is p: x and e, then step and n, then d.
            S_DIV_X: state <= S_WAIT_X;
            S_WAIT_X: if (div_done) begin
                put(base, div_q[15:0]);
                if (job == 2'd1) long_x <= div_q[15:0];
                state <= S_PUT_E;
            end
            S_PUT_E: begin                     // (and the second division starts)
                put(base + 5'd2, div_r);
                state <= S_WAIT_STEP;
            end
            // (The quotient is the step plus 65536: bit 16 is low for a step below 0.)
            S_WAIT_STEP: if (div_done) begin
                put(base + 5'd1, div_q[15:0]);
                if (job == 2'd1) long_step <= {!div_q[16], div_q[15:0]};
                state <= S_PUT_N;
            end
            S_PUT_N: begin
                put(base + 5'd3, div_r);
                state <= S_PUT_D;
            end
            S_PUT_D: begin
                put(base + 5'd4, dy);
                next_job();
            end

            S_ZEROS: begin
                put(base + 5'(k), 16'd0);
                k <= k + 3'd1;
                if (k == 3'd4) next_job();
            end

            S_END: begin
                done  <= 1'b1;
                state <= S_IDLE;
            end

            default: state <= S_IDLE;
        endcase

        if (rst) begin
            state <= S_IDLE;
            wr    <= 1'b0;
            done  <= 1'b0;
        end
    end

    // ---- what the user promises ------------------------------------------------------
    // Assumed in a proof, checked in simulation (rtl/common/promise.sv), and
    // not in the hardware.
    promise not_go_while_busy (.clk, .rst, .kept(!(go && busy)));
    promise height_to_1024    (.clk, .rst, .kept(!go || height <= 11'd1024));
endmodule
