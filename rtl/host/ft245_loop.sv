// Loopback test of the FT232H link: every byte the PC sends over it comes
// back. What happened is counted, and read over the UART, which works whether
// or not the link does. Used by boards/ulx3s/top_ft245_loop.sv with
// sw/host/ft245_test.py; it is not part of the renderer.
//
//   0x0000 FT_ID     read only   fixed value: this is the test design
//   0x0500 FT_CTRL   write       [0] 1: do not send the bytes back, only count them
//                                [1] 1: clear: reset the link and the counters
//                    read        [0]
//   0x0504 FT_CLOCK  read only   ft_clk against the system clock: how many times
//                                8 of its clocks went by in the last hundredth of a
//                                second. 60 MHz reads 75000; 0: it stands still
//   0x0508 FT_TAKEN  read only   bytes from the PC since the last clear
//   0x050C FT_GIVEN  read only   bytes handed to the link for the PC since then
//   0x0510 FT_CRC    read only   CRC-32 of the bytes from the PC (as zlib.crc32),
//                                so a wrong byte can be told from one that went
//                                wrong on the way back
//
// Keep this table in step with sw/host/ft245_test.py.
module ft245_loop #(
    parameter int unsigned CLK_HZ       = 83_333_333,
    parameter int unsigned UART_BAUD    = 3_000_000,
    parameter int unsigned FIFO_DEPTH   = 2048,
    parameter int unsigned READ_CLOCKS  = 4,             // see ft245_bus.sv
    parameter int unsigned GATE_CLOCKS  = CLK_HZ / 100  // how long ft_clk is counted
) (
    input  logic       clk,
    input  logic       rst,         // synchronous, active high

    input  logic       uart_rxd,
    output logic       uart_txd,
    output logic [7:0] led,         // [0] blinks with ft_clk, the others count bytes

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
    localparam logic [31:0] ID = 32'h4654_0001;  // "FT", version 1

    localparam logic [15:0] A_ID    = 16'h0000;
    localparam logic [15:0] A_CTRL  = 16'h0500;
    localparam logic [15:0] A_CLOCK = 16'h0504;
    localparam logic [15:0] A_TAKEN = 16'h0508;
    localparam logic [15:0] A_GIVEN = 16'h050C;
    localparam logic [15:0] A_CRC   = 16'h0510;

    // ---- registers, over the UART ----------------------------------------------
    logic        bus_valid, bus_write;
    logic [15:0] bus_addr;
    logic [31:0] bus_wdata, bus_rdata;
    logic        rx_overflow;

    host_uart #(.CLK_HZ(CLK_HZ), .BAUD(UART_BAUD)) u_host (
        .clk, .rst, .rxd(uart_rxd), .txd(uart_txd),
        .bus_valid, .bus_write, .bus_addr, .bus_wdata, .bus_ready(1'b1), .bus_rdata,
        .rx_overflow
    );
    wire _unused = &{1'b0, rx_overflow, bus_wdata[31:2]};

    logic        drop;
    logic [31:0] taken, given, crc;
    logic [31:0] ft_rate;

    always_comb begin
        unique case (bus_addr)
            A_ID:    bus_rdata = ID;
            A_CTRL:  bus_rdata = {31'd0, drop};
            A_CLOCK: bus_rdata = ft_rate;
            A_TAKEN: bus_rdata = taken;
            A_GIVEN: bus_rdata = given;
            A_CRC:   bus_rdata = ~crc;
            default: bus_rdata = '0;
        endcase
    end

    // A clear lasts a few clocks. link_arst starts high, so the link is reset
    // from power-up too.
    /* verilator lint_off PROCASSINIT */
    logic       link_arst = 1'b1;
    /* verilator lint_on PROCASSINIT */
    logic [2:0] clear_left;
    wire        wr_ctrl = bus_valid && bus_write && bus_addr == A_CTRL;

    always_ff @(posedge clk) begin
        link_arst <= rst || (clear_left != '0);
        if (rst) begin
            drop       <= 1'b0;
            clear_left <= '1;
        end else begin
            if (wr_ctrl) drop <= bus_wdata[0];
            if (wr_ctrl && bus_wdata[1]) clear_left <= '1;
            else if (clear_left != '0)   clear_left <= clear_left - 1'b1;
        end
    end

    // ---- the link, and the way back ----------------------------------------------
    logic [7:0] rx_data;
    logic       rx_valid, rx_ready, tx_ready;

    ft245_sync #(.FIFO_DEPTH(FIFO_DEPTH), .READ_CLOCKS(READ_CLOCKS)) u_link (
        .clk, .arst(link_arst),
        .rx_data, .rx_valid, .rx_ready,
        .tx_data(rx_data), .tx_valid(rx_valid && !drop), .tx_ready,
        .ft_clk, .ft_data_in, .ft_data_out, .ft_data_oe,
        .ft_rxf_n, .ft_txe_n, .ft_rd_n, .ft_wr_n, .ft_oe_n
    );
    assign rx_ready = drop || tx_ready;

    // ---- counters ------------------------------------------------------------------
    function automatic logic [31:0] crc32(input logic [31:0] sofar, input logic [7:0] data);
        logic [31:0] c;
        c = sofar ^ {24'd0, data};
        for (int i = 0; i < 8; i++) c = (c >> 1) ^ (c[0] ? 32'hEDB8_8320 : 32'd0);
        return c;
    endfunction

    logic       took, gave;
    logic [7:0] took_data;
    always_ff @(posedge clk) begin
        took      <= rx_valid && rx_ready;
        gave      <= rx_valid && rx_ready && !drop;
        took_data <= rx_data;
        if (rst || clear_left != '0) begin
            taken <= '0;
            given <= '0;
            crc   <= '1;
        end else begin
            if (took) begin
                taken <= taken + 32'd1;
                crc   <= crc32(crc, took_data);
            end
            if (gave) given <= given + 32'd1;
        end
    end

    // ---- ft_clk's frequency ----------------------------------------------------------
    // A divider on ft_clk, no reset since the clock may not run. Its fourth bit
    // changes every 8 clocks, slow enough for the system clock to see every
    // change; the changes are counted for GATE_CLOCKS.
    /* verilator lint_off PROCASSINIT */
    logic [25:0] ft_div = '0;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge ft_clk) ft_div <= ft_div + 1'b1;

    logic ft_slow, ft_slow_last, ft_blink;
    sync_ff #(.WIDTH(2)) u_ft_slow (.clk, .d({ft_div[25], ft_div[3]}), .q({ft_blink, ft_slow}));

    logic [31:0] gate, changes;
    always_ff @(posedge clk) begin
        ft_slow_last <= ft_slow;
        if (rst) begin
            gate    <= '0;
            changes <= '0;
            ft_rate <= '0;
        end else if (gate == GATE_CLOCKS - 1) begin
            gate    <= '0;
            changes <= '0;
            ft_rate <= changes + 32'(ft_slow != ft_slow_last);
        end else begin
            gate    <= gate + 32'd1;
            changes <= changes + 32'(ft_slow != ft_slow_last);
        end
    end

    assign led = {taken[26:20], ft_blink};
endmodule
