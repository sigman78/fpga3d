// Testbench for rtl/common/fifo_async.sv, for the proof and for
// sim/cocotb/test_fifo_async.py: the FIFO with its two resets
// made as in the design, from one event through a reset_sync on each clock.
// The event may come at any time and be as short as it likes, and either
// clock may stand still for as long as it likes. The properties are in the
// FIFO itself.
module fifo_async_tb #(
    parameter int unsigned WIDTH = 4,
    parameter int unsigned DEPTH = 4
) (
    input  logic             arst,
    input  logic             wr_clk,
    input  logic [WIDTH-1:0] in_data,
    input  logic             in_valid,
    output logic             in_ready,
    output logic [$clog2(DEPTH):0] in_room,
    input  logic             rd_clk,
    output logic [WIDTH-1:0] out_data,
    output logic             out_valid,
    input  logic             out_ready
);
    logic wr_rst, rd_rst;
    reset_sync u_wr_rst (.clk(wr_clk), .arst(arst), .rst(wr_rst));
    reset_sync u_rd_rst (.clk(rd_clk), .arst(arst), .rst(rd_rst));

`ifdef FORMAL
    // The synchronisers start released, and never hold a reset that is still to
    // come (01): both sides are only ever reset at the same moment. Induction
    // has to be told, since it starts from any state.
    initial begin
        u_wr_rst.sync = 2'b00;
        u_rd_rst.sync = 2'b00;
    end
    always_comb begin
        assert (u_wr_rst.sync != 2'b01);
        assert (u_rd_rst.sync != 2'b01);
    end
`endif

    fifo_async #(.WIDTH(WIDTH), .DEPTH(DEPTH)) u_fifo (.*);
endmodule
