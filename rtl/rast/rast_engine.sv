// The rasteriser's engine: draws one trapezoid.
//
// What is drawn is defined by sim/models/raster_model.py; this is how.
//
// Rows. A small state machine goes through the rows, four clocks of
// preparation for each, in which the two edges also step on to the next row
// (rtl/rast/rast_edge.sv, three clocks):
//
//   S_ROW    more rows?  take the edges' x: the walk starts at the left
//            edge's and stops at the right edge's or the surface's width.
//            Start the multiplication row * width, and the edges' step.
//   S_ADDR   row * width is there: add the surface's address and the x.
//            How many pixels the walk has to go.
//   S_STEP   the address of the first pixel in memory. The depth of the next
//            row's first pixel: per row, and one pixel's worth more if the
//            left edge has just taken its extra pixel.
//   S_SPAN   walk along the row, one pixel a clock.
//
// The walk. Pixels left of the surface (x < 0) are stepped through without
// drawing: they only move the depth along. Every other pixel goes into the
// pipeline below. The walk waits when too many pixels are on their way.
// Whether there is a pixel left to do is kept in a flip-flop (`more`), next
// to a count of them, so that each clock's decisions start from flip-flops
// and not from a comparison of two 16-bit numbers.
//
// The pixel pipeline never stops, which keeps it simple:
//
//   p0      the pixel: memory address, depth, place in the depth buffer.
//           The depth buffer is asked for its value.
//   p1, p2  ... which takes three clocks (rtl/rast/rast_depth.sv).
//   p3      the value is there: nearer?
//   p4      if so, the new depth is written to the depth buffer, and the
//           memory address goes into a FIFO.
//
// From the FIFO the addresses go out as memory writes, as fast as the memory
// takes them. Since the pipeline cannot wait, the FIFO must always have room
// for what is in it: the engine counts the pixels on their way, from the walk
// to leaving the FIFO (or failing the depth test), and the walk goes on only
// while that count is below the FIFO's size.
//
// Two pixels of the same address are never in the pipeline together (a
// trapezoid has every pixel once, and the next one starts after this one has
// finished), so a depth is never read while its newer value is on the way.
module rast_engine #(
    parameter int unsigned AW          = 24,
    parameter int unsigned DEPTH_WORDS = 320 * 240,   // size of the depth buffer
    parameter int unsigned DAW         = 17,          // its address width
    parameter int unsigned PARAMS      = 19,
    parameter int unsigned FIFO_DEPTH  = 32
) (
    input  logic                 clk,
    input  logic                 rst,        // synchronous, active high

    input  logic                 start,      // one clock: draw the trapezoid in `params`
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [16*PARAMS-1:0] params,     // must not change while `working` (word 0, the colour, is not used here)
    /* verilator lint_on UNUSEDSIGNAL */
    input  logic [AW-1:0]        dst_base,
    input  logic [10:0]          dst_w,
    input  logic [10:0]          dst_h,
    input  logic                 depth_test,
    input  logic                 depth_write,
    output logic                 working,

    output logic [DAW-1:0]       depth_raddr,
    input  logic [15:0]          depth_rdata,   // three clocks after the address
    output logic                 depth_wr,
    output logic [DAW-1:0]       depth_waddr,
    output logic [15:0]          depth_wdata,

    output logic                 req_valid,     // a memory write of the trapezoid's colour
    input  logic                 req_ready,
    output logic [AW-1:0]        req_addr
);
    // ---- the parameter words (see rtl/rast/rast_regs.sv) ------------------------
    // (Plain slices of `params`, not a function that picks word k: such a
    // function would read `params` without having it among its arguments,
    // and a simulator need not notice then when the result changes.)
    wire [15:0] p_y     = params[16*1  +: 16];
    wire [15:0] p_rows  = params[16*2  +: 16];
    wire [15:0] p_lx    = params[16*3  +: 16];
    wire [15:0] p_lstep = params[16*4  +: 16];
    wire [15:0] p_le    = params[16*5  +: 16];
    wire [15:0] p_ln    = params[16*6  +: 16];
    wire [15:0] p_ld    = params[16*7  +: 16];
    wire [15:0] p_rx    = params[16*8  +: 16];
    wire [15:0] p_rstep = params[16*9  +: 16];
    wire [15:0] p_re    = params[16*10 +: 16];
    wire [15:0] p_rn    = params[16*11 +: 16];
    wire [15:0] p_rd    = params[16*12 +: 16];
    wire [31:0] p_z     = params[16*13 +: 32];
    wire [31:0] p_zrow  = params[16*15 +: 32];
    wire [31:0] p_zx    = params[16*17 +: 32];

    // ---- rows -----------------------------------------------------------------
    typedef enum logic [2:0] {S_IDLE, S_ROW, S_ADDR, S_STEP, S_SPAN} state_t;
    state_t state;

    logic [15:0] y;           // this row
    logic [15:0] rows;        // rows still to do, this one included
    logic [31:0] z;           // depth of this row's first pixel, 16.16
    logic [31:0] zrow_more;   // per row plus per pixel

    wire         more_rows = (rows != 16'd0);
    wire         edge_go   = (state == S_ROW) && more_rows;

    logic [15:0] xl, xr;
    logic        extra_l;

    /* verilator lint_off PINCONNECTEMPTY */
    rast_edge u_left (
        .clk(clk), .rst(rst),
        .load(start), .x0(p_lx), .e0(p_le),
        .go(edge_go), .step(p_lstep), .n(p_ln), .d(p_ld),
        .x(xl), .e(), .extra(extra_l)
    );

    rast_edge u_right (
        .clk(clk), .rst(rst),
        .load(start), .x0(p_rx), .e0(p_re),
        .go(edge_go), .step(p_rstep), .n(p_rn), .d(p_rd),
        .x(xr), .e(), .extra()
    );
    /* verilator lint_on PINCONNECTEMPTY */

    // ---- the walk along a row ---------------------------------------------------
    logic               visible;     // the row is on the surface
    logic signed [15:0] px;          // the pixel the walk is at
    logic signed [15:0] stop;        // the first pixel not to draw
    logic signed [16:0] left;        // pixels still to walk, this one included (negative: none)
    logic               more;        // there are any
    logic [31:0]        zz;          // its depth
    logic [20:0]        product;     // row * width
    logic [20:0]        at;          // row * width + px: the pixel's number on the surface
    logic [AW-1:0]      line_addr;   // memory address of the row's pixel 0
    logic [AW-1:0]      mem_addr;    // memory address of the pixel

    localparam int unsigned CW = $clog2(FIFO_DEPTH + 1);
    logic [CW-1:0] on_the_way;       // pixels between the walk and the memory
    wire           room = (on_the_way != CW'(FIFO_DEPTH));

    wire walking  = (state == S_SPAN) && more;
    wire emit     = walking && !px[15] && room;
    wire advance  = walking && (px[15] || room);

    always_ff @(posedge clk) begin
        zrow_more <= p_zrow + p_zx;   // the parameters are there well before it is used

        unique case (state)
            S_IDLE: ;
            S_ROW: begin
                visible <= (y < 16'(dst_h));
                product <= 21'(y[9:0]) * 21'(dst_w);
                stop    <= ($signed(xr) < $signed({5'd0, dst_w})) ? xr : {5'd0, dst_w};
                px      <= xl;
                zz      <= z;
                if (more_rows) begin
                    rows  <= rows - 16'd1;
                    state <= S_ADDR;
                end else begin
                    state <= S_IDLE;
                end
            end
            S_ADDR: begin
                at        <= product + 21'(px);        // px sign-extended; adds up to the right pixel
                line_addr <= dst_base + AW'(product);  //   again once the walk has reached x = 0
                left      <= 17'(stop) - 17'(px);
                state     <= S_STEP;
            end
            S_STEP: begin
                mem_addr <= line_addr + AW'(px);
                z        <= z + (extra_l ? zrow_more : p_zrow);
                y        <= y + 16'd1;
                more     <= visible && (left > 17'sd0);
                state    <= S_SPAN;
            end
            S_SPAN: begin
                if (!more) state <= S_ROW;
                if (advance) begin
                    left     <= left - 17'sd1;
                    more     <= (left != 17'sd1);
                    px       <= px + 16'sd1;
                    at       <= at + 21'd1;
                    mem_addr <= mem_addr + AW'(1);
                    zz       <= zz + p_zx;
                end
            end
            default: state <= S_IDLE;
        endcase

        if (start) begin
            y     <= p_y;
            rows  <= p_rows;
            z     <= p_z;
            state <= S_ROW;
        end

        if (rst) state <= S_IDLE;
    end

    // ---- the pixel pipeline -------------------------------------------------------
    // p0: from the walk.
    logic          v0;
    logic [AW-1:0] m0;
    logic [20:0]   at0;
    logic [15:0]   z0;

    // p1..p3: waiting for the depth buffer. k: the pixel has a place in it.
    logic           v1, v2, v3;
    logic           k1, k2, k3;
    logic [AW-1:0]  m1, m2, m3;
    logic [DAW-1:0] d1, d2, d3;
    logic [15:0]    z1, z2, z3;

    assign depth_raddr = at0[DAW-1:0];

    wire nearer = k3 && (z3 < depth_rdata);
    wire pass   = !depth_test || nearer;

    // p4
    logic          fifo_in_valid;
    logic [AW-1:0] fifo_in_addr;
    logic          rejected;      // a pixel has just failed the depth test

    always_ff @(posedge clk) begin
        v0  <= emit && !rst;
        m0  <= mem_addr;
        at0 <= at;
        z0  <= zz[31:16];

        v1 <= v0 && !rst;
        k1 <= (at0 < 21'(DEPTH_WORDS));
        m1 <= m0;
        d1 <= at0[DAW-1:0];
        z1 <= z0;

        v2 <= v1 && !rst;
        {k2, m2, d2, z2} <= {k1, m1, d1, z1};

        v3 <= v2 && !rst;
        {k3, m3, d3, z3} <= {k2, m2, d2, z2};

        depth_wr      <= v3 && pass && depth_write && k3 && !rst;
        depth_waddr   <= d3;
        depth_wdata   <= z3;
        fifo_in_valid <= v3 && pass && !rst;
        fifo_in_addr  <= m3;
        rejected      <= v3 && !pass && !rst;
    end

    // ---- to the memory --------------------------------------------------------------
    /* verilator lint_off PINCONNECTEMPTY */
    fifo_sync #(.WIDTH(AW), .DEPTH(FIFO_DEPTH)) u_fifo (
        .clk      (clk),
        .rst      (rst),
        .in_data  (fifo_in_addr),
        .in_valid (fifo_in_valid),
        .in_ready (),               // always: see on_the_way
        .out_data (req_addr),
        .out_valid(req_valid),
        .out_ready(req_ready)
    );
    /* verilator lint_on PINCONNECTEMPTY */

    wire taken = req_valid && req_ready;

    always_ff @(posedge clk) begin
        if (rst) on_the_way <= '0;
        else     on_the_way <= on_the_way + CW'(emit) - CW'(rejected) - CW'(taken);
    end

    assign working = (state != S_IDLE) || (on_the_way != '0) || depth_wr;
endmodule
