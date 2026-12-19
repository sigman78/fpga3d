// Simulation top for test_fb_scanout.py: the framebuffer scan-out with a
// video timing generator, in a tiny video mode (40x12 visible, 48x17 total)
// so that many frames are cheap. The framebuffer is 20x6: neither size is a
// power of two, as on the board. The test supplies
// both clocks, the memory and the registers' values.
//
// The alternative picture is made from the coordinates, so the test can tell
// that it comes through aligned.
module tb_fb #(
    parameter int unsigned H_ACTIVE = 40,
    parameter int unsigned H_FP     = 2,
    parameter int unsigned H_SYNC   = 4,
    parameter int unsigned H_BP     = 2,
    parameter int unsigned V_ACTIVE = 12,
    parameter int unsigned V_FP     = 1,
    parameter int unsigned V_SYNC   = 1,
    parameter int unsigned V_BP     = 3
) (
    input  logic        clk_sys,
    input  logic        rst_sys,
    input  logic        show,
    input  logic [23:0] base,
    output logic        overrun,
    output logic        req_valid,
    input  logic        req_ready,
    output logic [23:0] req_addr,
    input  logic        rsp_valid,
    input  logic [15:0] rsp_rdata,

    input  logic        clk_pix,
    input  logic        rst_pix,
    output logic [5:0]  x,
    output logic [4:0]  y,
    output logic        de,
    output logic        hsync,
    output logic        vsync,
    output logic [7:0]  r,
    output logic [7:0]  g,
    output logic [7:0]  b,
    output logic        de_out,
    output logic        hsync_out,
    output logic        vsync_out
);
    video_timing #(
        .H_ACTIVE(H_ACTIVE), .H_FP(H_FP), .H_SYNC(H_SYNC), .H_BP(H_BP),
        .V_ACTIVE(V_ACTIVE), .V_FP(V_FP), .V_SYNC(V_SYNC), .V_BP(V_BP)
    ) u_timing (.clk(clk_pix), .rst(rst_pix), .x(x), .y(y), .de(de), .hsync(hsync), .vsync(vsync));

    fb_scanout #(
        .H_ACTIVE(H_ACTIVE), .V_ACTIVE(V_ACTIVE), .V_TOTAL(V_ACTIVE + V_FP + V_SYNC + V_BP),
        .XW(6), .YW(5), .AW(24)
    ) u_scanout (
        .alt_r(8'(x)),
        .alt_g(8'(y)),
        .alt_b(8'(x) ^ 8'hFF),
        .*
    );
endmodule
