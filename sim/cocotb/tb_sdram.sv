// Simulation top for test_sdram_ctrl.py: the controller wired to the SDRAM
// model the way the board wires it to the chip, including the inverted clock.
module tb_sdram #(
    parameter int unsigned CLK_HZ      = 25_000_000,
    parameter int unsigned CAS_LATENCY = 2
) (
    input  logic        clk,
    input  logic        rst,

    input  logic        req_valid,
    output logic        req_ready,
    input  logic        req_write,
    input  logic [23:0] req_addr,
    input  logic [15:0] req_wdata,
    output logic        rsp_valid,
    output logic [15:0] rsp_rdata,
    output logic        init_done,

    output int unsigned model_errors
);
    logic        sdram_csn, sdram_rasn, sdram_casn, sdram_wen;
    logic [1:0]  sdram_ba, sdram_dqm;
    logic [12:0] sdram_a;
    logic [15:0] sdram_dq_out, sdram_dq_in;
    logic        sdram_dq_oe;

    sdram_ctrl #(.CLK_HZ(CLK_HZ), .CAS_LATENCY(CAS_LATENCY)) u_ctrl (.*);

    // The refresh rule is checked over 32 refreshes in 250 us: the same rate as
    // the datasheet's 8192 in 64 ms, but a test need not run for 64 ms to see it.
    /* verilator lint_off PINCONNECTEMPTY */
    sdram_model #(.REF_WINDOW(32), .T_REF_NS(250_000.0)) u_sdram (
        .clk      (~clk),
        .power_off(rst),   // each test's reset counts as a power cycle of the chip
        .cke    (1'b1),
        .csn    (sdram_csn),
        .rasn   (sdram_rasn),
        .casn   (sdram_casn),
        .wen    (sdram_wen),
        .ba     (sdram_ba),
        .a      (sdram_a),
        .dqm    (sdram_dqm),
        .dq_i   (sdram_dq_out),
        .dq_i_oe(sdram_dq_oe),
        .dq_o   (sdram_dq_in),
        .dq_o_oe(),
        .errors (model_errors)
    );
    /* verilator lint_on PINCONNECTEMPTY */
endmodule
