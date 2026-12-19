// Host port over a UART: serial line in, register bus out.
//
//   rxd -> uart_rx -> fifo_sync -> pipe_reg -> host_bridge -> register bus
//   txd <- uart_tx <--------------------------'
//
// The FIFO is there because a UART receiver cannot be paused, while the bridge
// stops taking bytes whenever it is busy with the bus or with a reply. A read
// takes 3 bytes in and 4 bytes out, so a PC that sends reads without waiting
// for the replies builds up a backlog of about one byte per read. And a write
// to the 2D accelerator or the rasteriser waits for the drawing before it, for
// as long as that takes, while the line goes on delivering: at 3 Mbaud a byte
// every 280 clocks of 83.3 MHz. The PC's libraries count the drawing they have
// sent and stop to ask before the FIFO could be full (sw/host/gfx.py). If it
// ever fills, the byte is dropped and rx_overflow pulses for one clock.
//
// The FIFO's storage is a block RAM, whose output arrives late in the clock.
// The pipeline register after it lets the bridge decode each byte from a
// flip-flop instead, which is what makes this path fit in 10 ns. It is
// registered in the other direction too, so that the bridge's "ready" does
// not reach back into the FIFO's read address within the clock.
module host_uart #(
    parameter int unsigned CLK_HZ         = 25_000_000,
    parameter int unsigned BAUD           = 1_000_000,
    parameter int unsigned FIFO_DEPTH     = 1024,
    parameter int unsigned TIMEOUT_CLOCKS = CLK_HZ / 10  // 100 ms
) (
    input  logic        clk,
    input  logic        rst,          // synchronous, active high

    input  logic        rxd,          // asynchronous serial input
    output logic        txd,

    output logic        bus_valid,
    output logic        bus_write,
    output logic [15:0] bus_addr,
    output logic [31:0] bus_wdata,
    input  logic        bus_ready,
    input  logic [31:0] bus_rdata,

    output logic        rx_overflow   // one clock: a received byte was dropped
);
    logic [7:0] rx_data, fifo_data, cmd_data, reply_data;
    logic       rx_valid, fifo_ready, fifo_valid, fifo_pop;
    logic       cmd_valid, cmd_ready, reply_valid, reply_ready;

    uart_rx #(.CLK_HZ(CLK_HZ), .BAUD(BAUD)) u_rx (
        .clk(clk), .rst(rst), .rxd(rxd), .data(rx_data), .valid(rx_valid)
    );

    fifo_sync #(.WIDTH(8), .DEPTH(FIFO_DEPTH)) u_fifo (
        .clk      (clk),
        .rst      (rst),
        .in_data  (rx_data),
        .in_valid (rx_valid),
        .in_ready (fifo_ready),
        .out_data (fifo_data),
        .out_valid(fifo_valid),
        .out_ready(fifo_pop)
    );

    pipe_reg #(.WIDTH(8), .REGISTER_READY(1'b1)) u_pipe (
        .clk      (clk),
        .rst      (rst),
        .in_data  (fifo_data),
        .in_valid (fifo_valid),
        .in_ready (fifo_pop),
        .out_data (cmd_data),
        .out_valid(cmd_valid),
        .out_ready(cmd_ready)
    );

    assign rx_overflow = rx_valid && !fifo_ready;

    host_bridge #(.TIMEOUT_CLOCKS(TIMEOUT_CLOCKS)) u_bridge (
        .clk      (clk),
        .rst      (rst),
        .in_data  (cmd_data),
        .in_valid (cmd_valid),
        .in_ready (cmd_ready),
        .out_data (reply_data),
        .out_valid(reply_valid),
        .out_ready(reply_ready),
        .bus_valid(bus_valid),
        .bus_write(bus_write),
        .bus_addr (bus_addr),
        .bus_wdata(bus_wdata),
        .bus_ready(bus_ready),
        .bus_rdata(bus_rdata)
    );

    uart_tx #(.CLK_HZ(CLK_HZ), .BAUD(BAUD)) u_tx (
        .clk(clk), .rst(rst), .data(reply_data), .valid(reply_valid), .ready(reply_ready), .txd(txd)
    );
endmodule
