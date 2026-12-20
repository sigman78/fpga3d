// Simulation top for test_sdram_ctrl.py: the controller wired to the SDRAM
// model the way the board wires it to the chip, including the inverted clock.
module tb_sdram #(
    parameter int unsigned CLK_HZ      = 25_000_000,
    parameter int unsigned CAS_LATENCY = 2,
    // 1: with the board's pin registers between the controller and the chip
    // (boards/ulx3s/sdram_pads.sv: two on the way out, the data pins driven a
    // clock early, one on the way in) and the clock that the pins' delays
    // cost on top, as measured on the board: read data is 4 clocks later.
    parameter bit          PADS        = 1'b0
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

    // "The same row as the request before", as the design gives it to the
    // controller (there a register stage earlier).
    logic req_same;
    mem_same_row u_same_row (.clk, .valid(req_valid), .ready(req_ready), .row(req_addr[23:9]), .same(req_same));

    sdram_ctrl #(.CLK_HZ(CLK_HZ), .CAS_LATENCY(CAS_LATENCY), .READ_DELAY(CAS_LATENCY + (PADS ? 4 : 0))) u_ctrl (.*);

    // What the chip's pins see, and what comes back from them.
    logic [3:0]  cmd_pin;
    logic [1:0]  ba_pin, dqm_pin;
    logic [12:0] a_pin;
    logic [15:0] dq_out_pin, dq_pin;
    logic        oe_pin;

    if (PADS) begin : g_pads
        /* verilator lint_off PROCASSINIT */
        logic [3:0]  cmd_q = 4'b0111, cmd_pad = 4'b0111;
        /* verilator lint_on PROCASSINIT */
        logic [1:0]  ba_q, ba_pad, dqm_q, dqm_pad;
        logic [12:0] a_q, a_pad;
        logic [15:0] dq_out_q, dq_out_pad, dq_in_q;
        logic        oe_q, oe_pad;

        always_ff @(posedge clk) begin
            cmd_q    <= {sdram_csn, sdram_rasn, sdram_casn, sdram_wen};
            ba_q     <= sdram_ba;
            a_q      <= sdram_a;
            dqm_q    <= sdram_dqm;
            dq_out_q <= sdram_dq_out;
            oe_q     <= sdram_dq_oe;

            cmd_pad    <= cmd_q;
            ba_pad     <= ba_q;
            a_pad      <= a_q;
            dqm_pad    <= dqm_q;
            dq_out_pad <= dq_out_q;
            oe_pad     <= sdram_dq_oe || oe_q;

            dq_in_q     <= dq_pin;      // the pins' delays: the edge after the one an ideal pin would make
            sdram_dq_in <= dq_in_q;     // the input register
        end

        assign {cmd_pin, ba_pin, a_pin, dqm_pin, dq_out_pin, oe_pin} = {cmd_pad, ba_pad, a_pad, dqm_pad, dq_out_pad, oe_pad};
    end else begin : g_direct
        assign {cmd_pin, ba_pin, a_pin, dqm_pin, dq_out_pin, oe_pin}
             = {sdram_csn, sdram_rasn, sdram_casn, sdram_wen, sdram_ba, sdram_a, sdram_dqm, sdram_dq_out, sdram_dq_oe};
        assign sdram_dq_in = dq_pin;
    end

    // The refresh rule is checked over 32 refreshes in 250 us: the same rate as
    // the datasheet's 8192 in 64 ms, but a test need not run for 64 ms to see it.
    /* verilator lint_off PINCONNECTEMPTY */
    sdram_model #(.REF_WINDOW(32), .T_REF_NS(250_000.0)) u_sdram (
        .clk      (~clk),
        .power_off(rst),   // each test's reset counts as a power cycle of the chip
        .cke    (1'b1),
        .csn    (cmd_pin[3]),
        .rasn   (cmd_pin[2]),
        .casn   (cmd_pin[1]),
        .wen    (cmd_pin[0]),
        .ba     (ba_pin),
        .a      (a_pin),
        .dqm    (dqm_pin),
        .dq_i   (dq_out_pin),
        .dq_i_oe(oe_pin),
        .dq_o   (dq_pin),
        .dq_o_oe(),
        .errors (model_errors)
    );
    /* verilator lint_on PINCONNECTEMPTY */
endmodule
