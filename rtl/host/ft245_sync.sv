// The FT232H link as two byte streams on the system clock: rx is what the PC
// sent, tx is what goes back to it, both with valid and ready.
//
//   pins <-> ft245_bus (ft_clk) -> fifo_async -> pipe_reg -> rx
//                               <- fifo_async <------------- tx
//
// A pause works all the way: if rx is not taken, the FIFO fills, RD# stays
// high, the FT232H fills, and the PC's write waits. Nothing is ever dropped.
//
// arst resets the whole link on both clocks, and may come from any clock or
// none; it must come straight from a flip-flop or a pin. It acts at once even
// while ft_clk stands still, as it does until a PC program has switched the
// FT232H's synchronous mode on (fifo_async.sv says why that matters). The
// bytes inside are lost, those in the FT232H are not.
module ft245_sync #(
    parameter int unsigned FIFO_DEPTH   = 2048,  // each way; one block RAM holds 2048
    parameter int unsigned READ_CLOCKS  = 4,     // see ft245_bus.sv, both; 4: 15 MB/s from the PC
    parameter int unsigned BURST_CLOCKS = 256 * READ_CLOCKS
) (
    input  logic       clk,
    input  logic       arst,        // active high

    output logic [7:0] rx_data,     // from the PC
    output logic       rx_valid,
    input  logic       rx_ready,
    input  logic [7:0] tx_data,     // to the PC
    input  logic       tx_valid,
    output logic       tx_ready,

    // pins, see boards/ulx3s/ft245_pads.sv
    input  logic       ft_clk,
    input  logic [7:0] ft_data_in,
    output logic [7:0] ft_data_out,
    output logic       ft_data_oe,
    input  logic       ft_rxf_n,
    input  logic       ft_txe_n,
    output logic       ft_rd_n,
    output logic       ft_wr_n,
    output logic       ft_oe_n
);
    localparam int unsigned RB = $clog2(FIFO_DEPTH) + 1;

    logic rst, ft_rst;
    reset_sync u_rst    (.clk(clk),    .arst(arst), .rst(rst));
    reset_sync u_ft_rst (.clk(ft_clk), .arst(arst), .rst(ft_rst));

    logic [7:0]    take_data, give_data;
    logic          take_valid, give_valid, give_ready;
    logic [RB-1:0] room;

    ft245_bus #(.ROOM_BITS(RB), .ROOM_START(FIFO_DEPTH / 4), .BURST_CLOCKS(BURST_CLOCKS),
                .READ_CLOCKS(READ_CLOCKS)) u_bus (
        .ft_clk, .ft_rst,
        .ft_data_in, .ft_data_out, .ft_data_oe,
        .ft_rxf_n, .ft_txe_n, .ft_rd_n, .ft_wr_n, .ft_oe_n,
        .take_data, .take_valid, .room,
        .give_data, .give_valid, .give_ready
    );

    logic       in_ready;
    logic [7:0] fifo_data;
    logic       fifo_valid, fifo_ready;

    fifo_async #(.WIDTH(8), .DEPTH(FIFO_DEPTH)) u_rx_fifo (
        .wr_clk(ft_clk), .wr_rst(ft_rst),
        .in_data(take_data), .in_valid(take_valid), .in_ready(in_ready), .in_room(room),
        .rd_clk(clk), .rd_rst(rst),
        .out_data(fifo_data), .out_valid(fifo_valid), .out_ready(fifo_ready)
    );

    // ft245_bus proves this for a FIFO like the one here; watched all the same.
    promise a_byte_taken_finds_a_place (.clk(ft_clk), .rst(ft_rst), .kept(!(take_valid && !in_ready)));

    // The block RAM's output arrives late in the clock (see host_uart.sv).
    pipe_reg #(.WIDTH(8), .REGISTER_READY(1'b1)) u_rx_pipe (
        .clk, .rst,
        .in_data(fifo_data), .in_valid(fifo_valid), .in_ready(fifo_ready),
        .out_data(rx_data), .out_valid(rx_valid), .out_ready(rx_ready)
    );

    // Whoever sends is not in this reset, and an empty FIFO is ready also while
    // it is held in reset: a byte offered then has to wait.
    logic tx_fifo_ready;
    assign tx_ready = tx_fifo_ready && !rst;

    logic [RB-1:0] tx_room;
    wire _unused = &{1'b0, tx_room};

    fifo_async #(.WIDTH(8), .DEPTH(FIFO_DEPTH)) u_tx_fifo (
        .wr_clk(clk), .wr_rst(rst),
        .in_data(tx_data), .in_valid(tx_valid && !rst), .in_ready(tx_fifo_ready), .in_room(tx_room),
        .rd_clk(ft_clk), .rd_rst(ft_rst),
        .out_data(give_data), .out_valid(give_valid), .out_ready(give_ready)
    );
endmodule
