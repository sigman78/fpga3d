// The board-independent system on one clock: host port, register bus and its
// targets, SDRAM controller. A board wrapper supplies the clock and reset,
// connects the serial lines and turns the SDRAM signals into pins.
//
// Register bus address map (top byte of the 16-bit address picks the target):
//   0x00..  rtl/host/sys_regs.sv   ID, scratch, LEDs, buttons, frame counter
//   0x01..  rtl/mem/mem_regs.sv    word-at-a-time memory access for the PC
//   0x02..  rtl/mem/mem_bist.sv    memory self-test
// Any other address reads as zero and ignores writes.
module vgafpga_core #(
    parameter int unsigned CLK_HZ            = 100_000_000,
    parameter int unsigned UART_BAUD         = 1_000_000,
    parameter int unsigned HOST_FIFO_DEPTH   = 1024,
    parameter int unsigned SDRAM_CAS_LATENCY = 2,
    parameter int unsigned SDRAM_READ_DELAY  = SDRAM_CAS_LATENCY
) (
    input  logic        clk,
    input  logic        rst,           // synchronous, active high

    input  logic        uart_rxd,      // asynchronous
    output logic        uart_txd,

    input  logic [6:0]  buttons,       // asynchronous
    input  logic        video_vsync,   // from the video clock: one pulse per frame, many clocks long
    output logic [7:0]  led_value,
    output logic        led_override,

    output logic        sdram_csn,
    output logic        sdram_rasn,
    output logic        sdram_casn,
    output logic        sdram_wen,
    output logic [1:0]  sdram_ba,
    output logic [12:0] sdram_a,
    output logic [1:0]  sdram_dqm,
    output logic [15:0] sdram_dq_out,
    output logic        sdram_dq_oe,
    input  logic [15:0] sdram_dq_in
);
    // ---- signals from other clocks ---------------------------------------------
    logic [6:0] buttons_s;
    logic       vsync_s, vsync_q;

    sync_ff #(.WIDTH(7)) u_sync_buttons (.clk(clk), .d(buttons), .q(buttons_s));
    sync_ff #(.WIDTH(1)) u_sync_vsync   (.clk(clk), .d(video_vsync), .q(vsync_s));

    // The frame counter needs one tick per frame; the synchronised pulse lasts
    // many of our clocks, so take its rising edge.
    always_ff @(posedge clk) vsync_q <= vsync_s;
    wire frame_tick = vsync_s && !vsync_q;

    // ---- host port and register bus ------------------------------------------
    logic        bus_valid, bus_write, bus_ready;
    logic [15:0] bus_addr;
    logic [31:0] bus_wdata, bus_rdata;
    logic        rx_overflow;

    host_uart #(.CLK_HZ(CLK_HZ), .BAUD(UART_BAUD), .FIFO_DEPTH(HOST_FIFO_DEPTH)) u_host (
        .clk        (clk),
        .rst        (rst),
        .rxd        (uart_rxd),
        .txd        (uart_txd),
        .bus_valid  (bus_valid),
        .bus_write  (bus_write),
        .bus_addr   (bus_addr),
        .bus_wdata  (bus_wdata),
        .bus_ready  (bus_ready),
        .bus_rdata  (bus_rdata),
        .rx_overflow(rx_overflow)
    );

    wire         sel_sys  = (bus_addr[15:8] == 8'h00);
    wire         sel_mem  = (bus_addr[15:8] == 8'h01);
    wire         sel_bist = (bus_addr[15:8] == 8'h02);
    logic        sys_ready, mem_ready, bist_ready;
    logic [31:0] sys_rdata, mem_rdata, bist_rdata;

    always_comb begin
        bus_ready = 1'b1;
        bus_rdata = '0;
        if (sel_sys) begin
            bus_ready = sys_ready;
            bus_rdata = sys_rdata;
        end else if (sel_mem) begin
            bus_ready = mem_ready;
            bus_rdata = mem_rdata;
        end else if (sel_bist) begin
            bus_ready = bist_ready;
            bus_rdata = bist_rdata;
        end
    end

    sys_regs u_sys_regs (
        .clk         (clk),
        .rst         (rst),
        .bus_valid   (bus_valid && sel_sys),
        .bus_write   (bus_write),
        .bus_addr    (bus_addr),
        .bus_wdata   (bus_wdata),
        .bus_ready   (sys_ready),
        .bus_rdata   (sys_rdata),
        .buttons     (buttons_s),
        .frame_tick  (frame_tick),
        .rx_overflow (rx_overflow),
        .led_value   (led_value),
        .led_override(led_override)
    );

    // ---- memory: two users, one SDRAM controller ------------------------------
    // While a self-test runs it owns the memory and the PC's accesses wait.
    // The PC cannot start a self-test in the middle of one of its own accesses,
    // because both arrive over the same one-at-a-time register bus.
    //
    // The chosen request goes through a pipeline register on its way to the
    // controller, registered in both directions. Without it one clock would
    // have to cover the bus address decode, the user's request logic, this
    // choice and the controller's decision (and the same way back for
    // "ready"), which does not fit in 10 ns. It costs nothing in speed: the
    // controller takes 8 clocks per access, and the next request waits in the
    // register meanwhile.
    logic        mem_req_valid, mem_req_ready, mem_req_write, mem_rsp_valid;
    logic [23:0] mem_req_addr;
    logic [15:0] mem_req_wdata;

    logic        bist_busy, bist_req_valid, bist_req_ready, bist_req_write, bist_rsp_valid;
    logic [23:0] bist_req_addr;
    logic [15:0] bist_req_wdata;

    logic        sel_req_valid, sel_req_ready, sel_req_write;
    logic [23:0] sel_req_addr;
    logic [15:0] sel_req_wdata;

    logic        req_valid, req_ready, req_write, rsp_valid, init_done;
    logic [23:0] req_addr;
    logic [15:0] req_wdata, rsp_rdata;

    assign sel_req_valid  = bist_busy ? bist_req_valid : mem_req_valid;
    assign sel_req_write  = bist_busy ? bist_req_write : mem_req_write;
    assign sel_req_addr   = bist_busy ? bist_req_addr  : mem_req_addr;
    assign sel_req_wdata  = bist_busy ? bist_req_wdata : mem_req_wdata;
    assign bist_req_ready = sel_req_ready &&  bist_busy;
    assign mem_req_ready  = sel_req_ready && !bist_busy;

    pipe_reg #(.WIDTH(1 + 24 + 16), .REGISTER_READY(1'b1)) u_req_pipe (
        .clk      (clk),
        .rst      (rst),
        .in_data  ({sel_req_write, sel_req_addr, sel_req_wdata}),
        .in_valid (sel_req_valid),
        .in_ready (sel_req_ready),
        .out_data ({req_write, req_addr, req_wdata}),
        .out_valid(req_valid),
        .out_ready(req_ready)
    );
    assign bist_rsp_valid = rsp_valid &&  bist_busy;
    assign mem_rsp_valid  = rsp_valid && !bist_busy;

    mem_regs u_mem_regs (
        .clk      (clk),
        .rst      (rst),
        .bus_valid(bus_valid && sel_mem),
        .bus_write(bus_write),
        .bus_addr (bus_addr[7:0]),
        .bus_wdata(bus_wdata),
        .bus_ready(mem_ready),
        .bus_rdata(mem_rdata),
        .req_valid(mem_req_valid),
        .req_ready(mem_req_ready),
        .req_write(mem_req_write),
        .req_addr (mem_req_addr),
        .req_wdata(mem_req_wdata),
        .rsp_valid(mem_rsp_valid),
        .rsp_rdata(rsp_rdata),
        .init_done(init_done)
    );

    mem_bist #(.AW(24)) u_mem_bist (
        .clk      (clk),
        .rst      (rst),
        .bus_valid(bus_valid && sel_bist),
        .bus_write(bus_write),
        .bus_addr (bus_addr[7:0]),
        .bus_wdata(bus_wdata),
        .bus_ready(bist_ready),
        .bus_rdata(bist_rdata),
        .busy     (bist_busy),
        .req_valid(bist_req_valid),
        .req_ready(bist_req_ready),
        .req_write(bist_req_write),
        .req_addr (bist_req_addr),
        .req_wdata(bist_req_wdata),
        .rsp_valid(bist_rsp_valid),
        .rsp_rdata(rsp_rdata)
    );

    sdram_ctrl #(
        .CLK_HZ     (CLK_HZ),
        .CAS_LATENCY(SDRAM_CAS_LATENCY),
        .READ_DELAY (SDRAM_READ_DELAY)
    ) u_sdram (
        .clk         (clk),
        .rst         (rst),
        .req_valid   (req_valid),
        .req_ready   (req_ready),
        .req_write   (req_write),
        .req_addr    (req_addr),
        .req_wdata   (req_wdata),
        .rsp_valid   (rsp_valid),
        .rsp_rdata   (rsp_rdata),
        .init_done   (init_done),
        .sdram_csn   (sdram_csn),
        .sdram_rasn  (sdram_rasn),
        .sdram_casn  (sdram_casn),
        .sdram_wen   (sdram_wen),
        .sdram_ba    (sdram_ba),
        .sdram_a     (sdram_a),
        .sdram_dqm   (sdram_dqm),
        .sdram_dq_out(sdram_dq_out),
        .sdram_dq_oe (sdram_dq_oe),
        .sdram_dq_in (sdram_dq_in)
    );
endmodule
