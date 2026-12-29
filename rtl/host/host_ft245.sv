// Host port over the FT232H link: the FT232H's pins in, register bus out. The
// counterpart of host_uart.sv, with the same commands (host_bridge.sv).
//
//   pins <-> ft245_sync -> fifo_deep -> host_bridge -> register bus
//                       <--------------
//
// fifo_deep is where the link and the drawing overlap: what fits in it can be
// sent while the rasteriser is still busy with what came before. A frame of the
// Quake 2 level is 32 KB in the mean. (It is not ft245_sync's own FIFO that is
// so deep: with 16 block RAMs that one did not meet the clock.)
//
// Nothing is ever dropped here. While the bridge waits (a write to a drawing
// unit waits for the drawing before it) the FIFOs fill, then the FT232H, and
// then the PC's write waits.
//
// The replies have to be fetched, though: a PC that sends reads and never
// takes the answers fills the FIFO on the way back, and the bridge stands
// still in the middle of a reply. It does not hold the bus then, so the
// serial line's port goes on working.
//
// rx_byte and tx_byte are high for a clock for every byte the bridge took and
// gave. Counted, and compared with what the PC sent, they show a byte lost or
// doubled on the wires, which the commands themselves cannot
// (rtl/host/sys_regs.sv, FT_TAKEN).
module host_ft245 #(
    parameter int unsigned CLK_HZ         = 25_000_000,
    parameter int unsigned FIFO_DEPTH     = 2048,        // ft245_sync's, each way
    parameter int unsigned RX_DEPTH       = 32768,       // and behind it, from the PC: one block RAM holds 2048
    parameter int unsigned READ_CLOCKS    = 4,           // see ft245_bus.sv
    parameter int unsigned TIMEOUT_CLOCKS = CLK_HZ / 10  // 100 ms
) (
    input  logic        clk,
    input  logic        rst,          // synchronous, active high

    // pins, see boards/ulx3s/ft245_pads.sv
    input  logic        ft_clk,
    input  logic [7:0]  ft_data_in,
    output logic [7:0]  ft_data_out,
    output logic        ft_data_oe,
    input  logic        ft_rxf_n,
    input  logic        ft_txe_n,
    output logic        ft_rd_n,
    output logic        ft_wr_n,
    output logic        ft_oe_n,

    output logic        bus_valid,
    output logic        bus_write,
    output logic [15:0] bus_addr,
    output logic [31:0] bus_wdata,
    input  logic        bus_ready,
    input  logic [31:0] bus_rdata,

    output logic        rx_byte,
    output logic        tx_byte
);
    logic [7:0] cmd_data, reply_data;
    logic       cmd_valid, cmd_ready, reply_valid, reply_ready;
    logic [7:0] link_data;
    logic       link_valid, link_ready;

    // The link's reset acts on ft_clk too, at once: from a flip-flop of its
    // own, which starts high, so the link is reset from power-up.
    /* verilator lint_off PROCASSINIT */
    logic link_arst = 1'b1;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge clk) link_arst <= rst;

    ft245_sync #(.FIFO_DEPTH(FIFO_DEPTH), .READ_CLOCKS(READ_CLOCKS)) u_link (
        .clk, .arst(link_arst),
        .rx_data(link_data), .rx_valid(link_valid), .rx_ready(link_ready),
        .tx_data(reply_data), .tx_valid(reply_valid), .tx_ready(reply_ready),
        .ft_clk, .ft_data_in, .ft_data_out, .ft_data_oe,
        .ft_rxf_n, .ft_txe_n, .ft_rd_n, .ft_wr_n, .ft_oe_n
    );

    fifo_deep #(.WIDTH(8), .DEPTH(RX_DEPTH)) u_deep (
        .clk, .rst,
        .in_data(link_data), .in_valid(link_valid), .in_ready(link_ready),
        .out_data(cmd_data), .out_valid(cmd_valid), .out_ready(cmd_ready)
    );

    host_bridge #(.TIMEOUT_CLOCKS(TIMEOUT_CLOCKS)) u_bridge (
        .clk, .rst,
        .in_data(cmd_data), .in_valid(cmd_valid), .in_ready(cmd_ready),
        .out_data(reply_data), .out_valid(reply_valid), .out_ready(reply_ready),
        .bus_valid, .bus_write, .bus_addr, .bus_wdata, .bus_ready, .bus_rdata
    );

    // From flip-flops: they are counted elsewhere.
    always_ff @(posedge clk) begin
        rx_byte <= !rst && cmd_valid && cmd_ready;
        tx_byte <= !rst && reply_valid && reply_ready;
    end
endmodule
