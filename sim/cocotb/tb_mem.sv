// Simulation top for test_mem_regs.py: memory registers, SDRAM controller and
// SDRAM model, wired as in boards/ulx3s/top_ulx3s.sv.
module tb_mem (
    input  logic        clk,
    input  logic        rst,

    input  logic        bus_valid,
    input  logic        bus_write,
    input  logic [7:0]  bus_addr,
    input  logic [31:0] bus_wdata,
    output logic        bus_ready,
    output logic [31:0] bus_rdata,

    output int unsigned model_errors
);
    logic        req_valid, req_ready, req_write, rsp_valid, init_done;
    logic [23:0] req_addr;
    logic [15:0] req_wdata, rsp_rdata;

    logic        sdram_csn, sdram_rasn, sdram_casn, sdram_wen;
    logic [1:0]  sdram_ba, sdram_dqm;
    logic [12:0] sdram_a;
    logic [15:0] sdram_dq_out, sdram_dq_in;
    logic        sdram_dq_oe;

    mem_regs u_mem_regs (.*);

    logic req_same;
    mem_same_row u_same_row (.clk, .valid(req_valid), .ready(req_ready), .row(req_addr[23:9]), .same(req_same));

    sdram_ctrl #(.CLK_HZ(25_000_000), .CAS_LATENCY(2)) u_ctrl (.*);

    /* verilator lint_off PINCONNECTEMPTY */
    sdram_model u_sdram (
        .clk      (~clk),
        .power_off(rst),
        .cke      (1'b1),
        .csn      (sdram_csn),
        .rasn     (sdram_rasn),
        .casn     (sdram_casn),
        .wen      (sdram_wen),
        .ba       (sdram_ba),
        .a        (sdram_a),
        .dqm      (sdram_dqm),
        .dq_i     (sdram_dq_out),
        .dq_i_oe  (sdram_dq_oe),
        .dq_o     (sdram_dq_in),
        .dq_o_oe  (),
        .errors   (model_errors)
    );
    /* verilator lint_on PINCONNECTEMPTY */
endmodule
