// Framebuffer scan-out: the two halves of the display path and the three
// things that connect them across the clock boundary.
//
//   pixel clock                              system clock
//   fb_display --- fetch line n -----------> cdc_event --> fb_fetch --> memory
//   fb_display <-- pixels ---- line buffer (ram_dual_clock) <-- fb_fetch
//   fb_display <-- show ------ sync_ff <----------------------- `show`
//
// Everything on the left of the boundary runs on clk_pix, everything on the
// right on clk_sys; the two clocks need no fixed relation.
module fb_scanout #(
    parameter int unsigned H_ACTIVE = 640,
    parameter int unsigned V_ACTIVE = 480,
    parameter int unsigned V_TOTAL  = 525,
    parameter int unsigned XW       = 10,
    parameter int unsigned YW       = 10,
    parameter int unsigned AW       = 24,

    localparam int unsigned WIDTH  = H_ACTIVE / 2,
    localparam int unsigned HEIGHT = V_ACTIVE / 2,
    localparam int unsigned CW     = $clog2(WIDTH),
    localparam int unsigned OW     = $clog2(WIDTH * HEIGHT)
) (
    // ---- system clock side ----
    input  logic          clk_sys,
    input  logic          rst_sys,
    input  logic          show,       // 1: show the framebuffer (and read the memory for it)
    input  logic [AW-1:0] base,       // word address of the top left pixel
    output logic          overrun,    // one clock: a line arrived too late

    output logic          req_valid,  // memory, reads only
    input  logic          req_ready,
    output logic [AW-1:0] req_addr,
    input  logic          rsp_valid,
    input  logic [15:0]   rsp_rdata,

    // ---- pixel clock side ----
    input  logic          clk_pix,
    input  logic          rst_pix,
    input  logic [XW-1:0] x,
    input  logic [YW-1:0] y,
    input  logic          de,
    input  logic          hsync,
    input  logic          vsync,
    input  logic [7:0]    alt_r,      // the picture to show while `show` is 0
    input  logic [7:0]    alt_g,
    input  logic [7:0]    alt_b,

    output logic [7:0]    r,          // one clock later than x, y, de
    output logic [7:0]    g,
    output logic [7:0]    b,
    output logic          de_out,
    output logic          hsync_out,
    output logic          vsync_out
);
    logic          show_pix;
    logic          fetch_send, fetch_first, fetch_half;       // on clk_pix
    logic [OW-1:0] fetch_offset;
    logic          fetch_start, start_first, start_half;      // on clk_sys
    logic [OW-1:0] start_offset;
    logic          buf_we;
    logic [CW:0]   buf_waddr, buf_raddr;
    logic [15:0]   buf_wdata, buf_rdata;

    sync_ff #(.WIDTH(1)) u_sync_show (.clk(clk_pix), .d(show), .q(show_pix));

    fb_display #(
        .H_ACTIVE(H_ACTIVE), .V_ACTIVE(V_ACTIVE), .V_TOTAL(V_TOTAL), .XW(XW), .YW(YW)
    ) u_display (
        .clk       (clk_pix),
        .rst       (rst_pix),
        .show      (show_pix),
        .x         (x),
        .y         (y),
        .de        (de),
        .hsync     (hsync),
        .vsync     (vsync),
        .alt_r     (alt_r),
        .alt_g     (alt_g),
        .alt_b     (alt_b),
        .fetch_send  (fetch_send),
        .fetch_first (fetch_first),
        .fetch_half  (fetch_half),
        .fetch_offset(fetch_offset),
        .buf_addr  (buf_raddr),
        .buf_data  (buf_rdata),
        .r         (r),
        .g         (g),
        .b         (b),
        .de_out    (de_out),
        .hsync_out (hsync_out),
        .vsync_out (vsync_out)
    );

    cdc_event #(.WIDTH(2 + OW)) u_fetch_event (
        .src_clk  (clk_pix),
        .src_send (fetch_send),
        .src_data ({fetch_first, fetch_half, fetch_offset}),
        .dst_clk  (clk_sys),
        .dst_valid(fetch_start),
        .dst_data ({start_first, start_half, start_offset})
    );

    fb_fetch #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .AW(AW)) u_fetch (
        .clk      (clk_sys),
        .rst      (rst_sys),
        .enable   (show),
        .base     (base),
        .start    (fetch_start),
        .first    (start_first),
        .half_in  (start_half),
        .offset   (start_offset),
        .overrun  (overrun),
        .req_valid(req_valid),
        .req_ready(req_ready),
        .req_addr (req_addr),
        .rsp_valid(rsp_valid),
        .rsp_rdata(rsp_rdata),
        .buf_we   (buf_we),
        .buf_addr (buf_waddr),
        .buf_data (buf_wdata)
    );

    ram_dual_clock #(.WIDTH(16), .DEPTH(2 << CW)) u_line_buffer (
        .wr_clk (clk_sys),
        .wr_en  (buf_we),
        .wr_addr(buf_waddr),
        .wr_data(buf_wdata),
        .rd_clk (clk_pix),
        .rd_addr(buf_raddr),
        .rd_data(buf_rdata)
    );
endmodule
