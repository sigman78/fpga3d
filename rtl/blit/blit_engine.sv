// The 2D accelerator's engine: carries out one command as memory accesses.
// What the commands do is defined in sim/models/blit_model.py; this module
// makes the same accesses in the same order.
//
// A command is one rectangle (FILL, COPY) or four (BOX: top, bottom, left and
// right edge). For each rectangle, a few clocks of preparation:
//
//   S_LOAD   pick the rectangle
//   S_CLIP   cut it down to the surface (rtl/blit/blit_clip.sv, once per axis;
//            the answer takes three clocks)
//   S_ROW    nothing left? Otherwise: which row comes first
//   S_MUL    row * width, for the destination and for the source
//   S_ADDR   memory addresses of the first row's first pixel
//
// then for each row:
//
//   S_LINE   set up the row
//   S_READ   COPY only: read the row from the source into the line buffer
//   S_WRITE  write the row to the destination
//
// and S_NEXT moves on to the next rectangle or finishes.
//
// A row is read completely before it is written, so a copy onto itself or
// sideways within a row is safe. Rows go from the bottom up when the
// destination is lower than the source (`up`), so a copy downwards does not
// run over rows it has yet to read.
//
// Memory requests go out on a valid/ready port, one per clock when the memory
// keeps up. Reads are not waited for one by one: all the requests of a row
// may be out before the first answer is back; answers come in order, and the
// row is complete when as many answers have arrived as it has pixels.
//
// The line buffer holds 17 bits per pixel: the pixel, and whether it has the
// key colour and is to be left out. That is decided as the pixel arrives, so
// the write phase has only one bit to look at.
//
// A block RAM's output arrives late in the clock (almost 6 of the 10 ns on
// this FPGA), so nothing is decided from it directly: it goes into a
// register (u_pixel), and the write request is made from that.
module blit_engine #(
    parameter int unsigned AW = 24
) (
    input  logic               clk,
    input  logic               rst,        // synchronous, active high

    input  logic               start,      // one clock, only while not working
    input  logic [1:0]         op,         // these registers do not change while working
    input  logic               use_key,
    input  logic [AW-1:0]      dst_base,
    input  logic [10:0]        dst_w,
    input  logic [10:0]        dst_h,
    input  logic [AW-1:0]      src_base,
    input  logic [10:0]        src_stride,
    input  logic signed [15:0] x,
    input  logic signed [15:0] y,
    input  logic [15:0]        w,
    input  logic [15:0]        h,
    input  logic [15:0]        src_x,
    input  logic [15:0]        src_y,
    input  logic [15:0]        color,
    input  logic [15:0]        key,

    output logic               working,

    output logic               req_valid,
    input  logic               req_ready,
    output logic               req_write,
    output logic [AW-1:0]      req_addr,
    output logic [15:0]        req_wdata,
    input  logic               rsp_valid,  // an answer to a read, in the order asked
    input  logic [15:0]        rsp_rdata
);
    localparam logic [1:0] OP_BOX  = 2'd2;
    localparam logic [1:0] OP_COPY = 2'd3;

    typedef enum logic [3:0] {
        S_IDLE, S_LOAD, S_CLIP, S_ROW, S_MUL, S_ADDR, S_LINE, S_READ, S_WRITE, S_NEXT
    } state_t;
    state_t state;

    wire box  = (op == OP_BOX);
    wire copy = (op == OP_COPY);

    // ---- the rectangle, and its clipping ---------------------------------------
    logic [1:0]         edge_no;          // BOX: 0 top, 1 bottom, 2 left, 3 right
    logic signed [17:0] rect_x, rect_y;
    logic [15:0]        rect_w, rect_h;
    logic [1:0]         clip_wait;

    wire signed [17:0] x_wide = 18'(x);
    wire signed [17:0] y_wide = 18'(y);

    // What is left of the rectangle; valid from S_ROW until the next S_LOAD.
    wire        no_columns, no_rows;      // it is wholly outside
    wire [9:0]  x0, y0;                   // top left pixel drawn
    wire [10:0] width, height;            // pixels per row, rows
    wire [15:0] sx0, sy0;                 // source pixel that goes to x0, y0

    blit_clip u_clip_x (
        .clk(clk), .pos(rect_x), .len(rect_w), .limit(dst_w), .src(src_x),
        .empty(no_columns), .first(x0), .count(width), .src_first(sx0)
    );
    blit_clip u_clip_y (
        .clk(clk), .pos(rect_y), .len(rect_h), .limit(dst_h), .src(src_y),
        .empty(no_rows), .first(y0), .count(height), .src_first(sy0)
    );

    // ---- rows -------------------------------------------------------------------
    logic          up;                    // from the bottom row to the top one
    logic [9:0]    row;                   // first row drawn
    logic [15:0]   src_row;
    logic [20:0]   dst_product;           // row * dst_w
    logic [AW-1:0] src_product;           // src_row * src_stride
    logic [AW-1:0] dst_line, src_line;    // address of the current row's first pixel
    logic [10:0]   rows_left;

    // ---- pixels of one row ------------------------------------------------------
    logic [AW-1:0] ptr;                   // address of the next request
    logic [10:0]   left;                  // S_READ: requests still to make
                                          // S_WRITE: pixels still in the line buffer
    logic          more;                  // left != 0, kept as a flip-flop
    logic [10:0]   answers;               // S_READ: answers stored
    logic [9:0]    idx;                   // S_WRITE: the line buffer shows this pixel

    logic [9:0]    buf_raddr;
    logic [16:0]   buf_rdata;             // [16] leave this pixel out

    ram_dual_clock #(.WIDTH(17), .DEPTH(1024)) u_line (
        .wr_clk (clk),
        .wr_en  (rsp_valid),
        .wr_addr(answers[9:0]),
        .wr_data({use_key && (rsp_rdata == key), rsp_rdata}),
        .rd_clk (clk),
        .rd_addr(buf_raddr),
        .rd_data(buf_rdata)
    );

    // S_WRITE: line buffer -> u_pixel -> write request (or left out).
    // The buffer's output is one clock behind its address. Giving it the idx
    // of the next clock keeps the output in step with idx: pixel 0 while
    // anywhere else, so that it is there when S_WRITE begins.
    logic        pixel_in_ready, pixel_valid;
    logic [16:0] pixel;

    wire fetch     = (state == S_WRITE) && more;
    wire fetched   = fetch && pixel_in_ready;
    wire leave_out = copy && pixel[16];
    wire pixel_out = pixel_valid && (req_ready || leave_out); // written or left out

    always_comb begin
        if (state != S_WRITE) buf_raddr = 10'd0;
        else if (fetched)     buf_raddr = idx + 10'd1;
        else                  buf_raddr = idx;
    end

    pipe_reg #(.WIDTH(17)) u_pixel (
        .clk      (clk),
        .rst      (rst),
        .in_data  (buf_rdata),
        .in_valid (fetch),
        .in_ready (pixel_in_ready),
        .out_data (pixel),
        .out_valid(pixel_valid),
        .out_ready(req_ready || leave_out)
    );

    // u_pixel is empty outside S_WRITE.
    assign req_valid = ((state == S_READ) && more) || (pixel_valid && !leave_out);
    assign req_write = (state == S_WRITE);
    assign req_addr  = ptr;
    assign req_wdata = copy ? pixel[15:0] : color;   // FILL and BOX ignore the buffer's data

    always_ff @(posedge clk) begin
        if (rst) begin
            state   <= S_IDLE;
            working <= 1'b0;
        end else begin
            unique case (state)
                S_IDLE: begin
                    edge_no <= 2'd0;
                    // Downwards within a surface the copy must start at the bottom.
                    up      <= copy && ($signed({y[15], y}) > $signed({1'b0, src_y}));
                    if (start && op != 2'd0 && w != 16'd0 && h != 16'd0) begin
                        working <= 1'b1;
                        state   <= S_LOAD;
                    end
                end

                S_LOAD: begin
                    rect_x <= x_wide;
                    rect_y <= y_wide;
                    rect_w <= w;
                    rect_h <= h;
                    if (box) begin
                        if (edge_no[1]) rect_w <= 16'd1; else rect_h <= 16'd1;
                        if (edge_no == 2'd1) rect_y <= y_wide + $signed({2'b00, h}) - 18'sd1;
                        if (edge_no == 2'd3) rect_x <= x_wide + $signed({2'b00, w}) - 18'sd1;
                    end
                    clip_wait <= 2'd2;
                    state     <= S_CLIP;
                end

                S_CLIP: begin
                    clip_wait <= clip_wait - 2'd1;
                    if (clip_wait == 2'd0) state <= S_ROW;
                end

                S_ROW: begin
                    row       <= up ? 10'(y0 + 10'(height - 11'd1)) : y0;
                    src_row   <= up ? sy0 + 16'(height - 11'd1) : sy0;
                    rows_left <= height;
                    state     <= (no_columns || no_rows) ? S_NEXT : S_MUL;
                end

                S_MUL: begin
                    dst_product <= 21'(row) * 21'(dst_w);
                    src_product <= AW'(src_row) * AW'(src_stride);
                    state       <= S_ADDR;
                end

                S_ADDR: begin
                    dst_line <= dst_base + AW'(dst_product) + AW'(x0);
                    src_line <= src_base + src_product + AW'(sx0);
                    state    <= S_LINE;
                end

                S_LINE: begin
                    left    <= width;
                    more    <= 1'b1;      // a row has at least one pixel
                    idx     <= 10'd0;
                    answers <= 11'd0;
                    ptr     <= copy ? src_line : dst_line;
                    state   <= copy ? S_READ : S_WRITE;
                end

                S_READ: begin
                    if (more && req_ready) begin
                        left <= left - 11'd1;
                        more <= (left != 11'd1);
                        ptr  <= ptr + 1'b1;
                    end
                    if (rsp_valid) answers <= answers + 11'd1;
                    if (answers == width) begin
                        left  <= width;
                        more  <= 1'b1;
                        ptr   <= dst_line;
                        state <= S_WRITE;
                    end
                end

                S_WRITE: begin
                    if (fetched) begin
                        idx  <= idx + 10'd1;
                        left <= left - 11'd1;
                        more <= (left != 11'd1);
                    end
                    if (pixel_out) ptr <= ptr + 1'b1;
                    if (!more && !pixel_valid) begin
                        dst_line  <= up ? dst_line - AW'(dst_w) : dst_line + AW'(dst_w);
                        src_line  <= up ? src_line - AW'(src_stride) : src_line + AW'(src_stride);
                        rows_left <= rows_left - 11'd1;
                        state     <= (rows_left == 11'd1) ? S_NEXT : S_LINE;
                    end
                end

                S_NEXT: begin
                    edge_no <= edge_no + 2'd1;
                    if (box && edge_no != 2'd3) begin
                        state <= S_LOAD;
                    end else begin
                        working <= 1'b0;
                        state   <= S_IDLE;
                    end
                end

                default: state <= S_IDLE;
            endcase
        end
    end
endmodule
