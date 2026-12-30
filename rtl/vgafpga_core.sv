// The board-independent system: host port, register bus and its targets,
// SDRAM controller, and the video picture. A board wrapper supplies the clocks
// and resets, connects the serial lines, turns the SDRAM signals into pins and
// sends the picture to the display.
//
// Two clocks: clk is the system clock; clk_pix is the pixel clock, used by the
// video timing, the test pattern and the display half of the framebuffer
// (rtl/video/fb_scanout.sv is where the two meet). They need no fixed relation.
//
// Register bus address map (top byte of the 16-bit address picks the target):
//   0x00..  rtl/host/sys_regs.sv   ID, scratch, LEDs, buttons, frame counter
//   0x01..  rtl/mem/mem_regs.sv    word-at-a-time memory access for the PC
//   0x02..  rtl/mem/mem_bist.sv    memory self-test
//   0x03..  rtl/video/fb_regs.sv   framebuffer
//   0x04..  rtl/blit/blit_regs.sv  2D accelerator
//   0x05..  rtl/rast/rast_regs.sv  rasteriser (triangles)
// Any other address reads as zero and ignores writes.
//
// The PC has two ways to these registers, with the same commands: the serial
// line, always, and the FT232H link where the design has it (FT_LINK; the
// ft_* ports, docs/ft232h-link.md).
module vgafpga_core #(
    parameter int unsigned CLK_HZ            = 100_000_000,
    parameter int unsigned UART_BAUD         = 1_000_000,
    parameter int unsigned HOST_FIFO_DEPTH   = 4096,
    parameter bit          FT_LINK           = 1'b1,   // 0: without the FT232H link, its outputs idle
    parameter int unsigned FT_FIFO_DEPTH     = 2048,   // each way
    parameter int unsigned FT_RX_DEPTH       = 32768,  // and behind it, from the PC: 16 block RAMs
    parameter int unsigned FT_READ_CLOCKS    = 4,      // see rtl/host/ft245_bus.sv
    parameter int unsigned SDRAM_CAS_LATENCY = 2,
    parameter int unsigned SDRAM_READ_DELAY  = SDRAM_CAS_LATENCY,
    parameter bit          START_SCREEN      = 1'b1,   // a picture in the framebuffer after a reset; for 320x240 only
    // Video mode, as in rtl/video/video_timing.sv: 640x480 @ 60 Hz. The
    // framebuffer is half as wide and half as high.
    parameter int unsigned H_ACTIVE = 640,
    parameter int unsigned H_FP     = 16,
    parameter int unsigned H_SYNC   = 96,
    parameter int unsigned H_BP     = 48,
    parameter int unsigned V_ACTIVE = 480,
    parameter int unsigned V_FP     = 10,
    parameter int unsigned V_SYNC   = 2,
    parameter int unsigned V_BP     = 33
) (
    input  logic        clk,
    input  logic        rst,           // synchronous to clk, active high
    input  logic        clk_pix,
    input  logic        rst_pix,       // synchronous to clk_pix, active high

    input  logic        uart_rxd,      // asynchronous
    output logic        uart_txd,

    // The FT232H's bus, see boards/ulx3s/ft245_pads.sv. ft_clk is a clock of
    // its own and may stand still.
    input  logic        ft_clk,
    input  logic [7:0]  ft_data_in,
    output logic [7:0]  ft_data_out,
    output logic        ft_data_oe,
    input  logic        ft_rxf_n,
    input  logic        ft_txe_n,
    output logic        ft_rd_n,
    output logic        ft_wr_n,
    output logic        ft_oe_n,

    input  logic [6:0]  buttons,       // asynchronous
    output logic [7:0]  led_value,

    // The picture, on clk_pix. Sync signals are high during the pulse.
    output logic [7:0]  video_r,
    output logic [7:0]  video_g,
    output logic [7:0]  video_b,
    output logic        video_de,
    output logic        video_hsync,
    output logic        video_vsync,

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
    localparam int unsigned H_TOTAL = H_ACTIVE + H_FP + H_SYNC + H_BP;
    localparam int unsigned V_TOTAL = V_ACTIVE + V_FP + V_SYNC + V_BP;
    localparam int unsigned XW      = $clog2(H_TOTAL);
    localparam int unsigned YW      = $clog2(V_TOTAL);

    // ---- signals from other clocks ---------------------------------------------
    logic [6:0] buttons_s;
    logic       vsync_s, vsync_q;

    sync_ff #(.WIDTH(7)) u_sync_buttons (.clk(clk), .d(buttons), .q(buttons_s));
    // video_vsync comes straight from a register on clk_pix, as a signal sent
    // to another clock must.
    sync_ff #(.WIDTH(1)) u_sync_vsync   (.clk(clk), .d(video_vsync), .q(vsync_s));

    // The frame counter needs one tick per frame; the synchronised pulse lasts
    // many of our clocks, so take its rising edge.
    always_ff @(posedge clk) vsync_q <= vsync_s;
    wire frame_tick = vsync_s && !vsync_q;

    // ---- host ports and register bus -----------------------------------------
    // Two ports, port 0 the serial line and port 1 the FT232H link, and what
    // rtl/host/host_arbiter.sv makes of them: one that asks (host_*).
    logic [1:0]       port_valid, port_write, port_ready;
    logic [1:0][15:0] port_addr;
    logic [1:0][31:0] port_wdata;
    logic        host_valid, host_write, host_ready;
    logic [15:0] host_addr;
    logic [31:0] host_wdata, host_rdata;
    logic        rx_overflow;

    host_uart #(.CLK_HZ(CLK_HZ), .BAUD(UART_BAUD), .FIFO_DEPTH(HOST_FIFO_DEPTH)) u_host (
        .clk        (clk),
        .rst        (rst),
        .rxd        (uart_rxd),
        .txd        (uart_txd),
        .bus_valid  (port_valid[0]),
        .bus_write  (port_write[0]),
        .bus_addr   (port_addr[0]),
        .bus_wdata  (port_wdata[0]),
        .bus_ready  (port_ready[0]),
        .bus_rdata  (host_rdata),
        .rx_overflow(rx_overflow)
    );

    logic ft_rx_byte, ft_tx_byte;
    if (FT_LINK) begin : g_ft
        host_ft245 #(.CLK_HZ(CLK_HZ), .FIFO_DEPTH(FT_FIFO_DEPTH), .RX_DEPTH(FT_RX_DEPTH), .READ_CLOCKS(FT_READ_CLOCKS)) u_host_ft (
            .clk, .rst,
            .ft_clk, .ft_data_in, .ft_data_out, .ft_data_oe,
            .ft_rxf_n, .ft_txe_n, .ft_rd_n, .ft_wr_n, .ft_oe_n,
            .bus_valid(port_valid[1]),
            .bus_write(port_write[1]),
            .bus_addr (port_addr[1]),
            .bus_wdata(port_wdata[1]),
            .bus_ready(port_ready[1]),
            .bus_rdata(host_rdata),
            .rx_byte  (ft_rx_byte),
            .tx_byte  (ft_tx_byte)
        );
    end else begin : g_no_ft
        assign {port_valid[1], port_write[1], port_addr[1], port_wdata[1]} = '0;
        assign {ft_data_out, ft_data_oe, ft_rx_byte, ft_tx_byte} = '0;
        assign {ft_rd_n, ft_wr_n, ft_oe_n} = 3'b111;
        wire _unused_ft = &{1'b0, ft_clk, ft_data_in, ft_rxf_n, ft_txe_n, port_ready[1]};
    end

    host_arbiter u_host_arbiter (
        .clk, .rst,
        .valid(port_valid), .write(port_write), .addr(port_addr), .wdata(port_wdata), .ready(port_ready),
        .bus_valid(host_valid), .bus_write(host_write), .bus_addr(host_addr), .bus_wdata(host_wdata), .bus_ready(host_ready)
    );

    // A bridge holds an access until it is answered. Between the bridges and the
    // targets sit two register stages, for the sake of the clock:
    //  - The way there: the access, and which target it is for, come out of
    //    flip-flops (bus_*, sel_*). A target sees it (bus_valid) until it
    //    takes it, and never twice. Without this stage the bridge's address
    //    went through the choice of the target, and whether that is free,
    //    into the registers themselves in one clock, which was among the
    //    slowest paths (docs/hist/2026-12-21-bus-register.md).
    //  - The way back: the clock after that, the bridge gets its answer from
    //    flip-flops (bus_done, one read value per target, and which target
    //    it was) instead of through every register's read multiplexer.
    // So an access takes three clocks where nothing makes it wait. The
    // serial line leaves far more between two; the FT232H link brings a word
    // of a block in about 11, two bytes at 15 MB/s.
    logic        bus_valid, bus_write;
    logic [15:0] bus_addr;
    logic [31:0] bus_wdata;
    logic        sel_sys, sel_mem, sel_bist, sel_fb, sel_blit, sel_rast, sel_none;
    logic        sys_ready, mem_ready, bist_ready, fb_ready, blit_ready, rast_ready;
    logic [31:0] sys_rdata, mem_rdata, bist_rdata, fb_rdata, blit_rdata, rast_rdata;
    logic        bus_done;
    logic        bus_taken;
    logic [1:0]  rast_kind, rast_kind_next;     // what a write to the rasteriser's register at this address waits for

    rast_write_kind u_rast_kind (.addr(host_addr[7:0]), .kind(rast_kind_next));

    always_ff @(posedge clk) begin
        bus_valid <= !rst && host_valid && !bus_done && !bus_taken;
        bus_write <= host_write;
        bus_addr  <= host_addr;
        rast_kind <= rast_kind_next;
        bus_wdata <= host_wdata;
        sel_sys   <= (host_addr[15:8] == 8'h00);
        sel_mem   <= (host_addr[15:8] == 8'h01);
        sel_bist  <= (host_addr[15:8] == 8'h02);
        sel_fb    <= (host_addr[15:8] == 8'h03);
        sel_blit  <= (host_addr[15:8] == 8'h04);
        sel_rast  <= (host_addr[15:8] == 8'h05);
        sel_none  <= (host_addr[15:8] > 8'h05);
    end

    // The two drawing units take turns: a write to one waits while the other
    // is busy, as it waits while its own unit is. So what the PC sends is
    // drawn in the order it was sent, whichever unit each command is for.
    logic        blit_busy, rast_busy;
    wire         blit_wait = bus_write && rast_busy;
    wire         rast_wait = bus_write && blit_busy;

    assign bus_taken = bus_valid && ((sel_sys  && sys_ready)
                                  || (sel_mem  && mem_ready)
                                  || (sel_bist && bist_ready)
                                  || (sel_fb   && fb_ready)
                                  || (sel_blit && blit_ready && !blit_wait)
                                  || (sel_rast && rast_ready && !rast_wait)
                                  || sel_none);

    logic [5:0]  sel_q;
    logic [31:0] sys_rdata_q, mem_rdata_q, bist_rdata_q, fb_rdata_q, blit_rdata_q, rast_rdata_q;

    always_ff @(posedge clk) begin
        bus_done     <= !rst && bus_taken;
        sel_q        <= {sel_rast, sel_blit, sel_fb, sel_bist, sel_mem, sel_sys};
        sys_rdata_q  <= sys_rdata;
        mem_rdata_q  <= mem_rdata;
        bist_rdata_q <= bist_rdata;
        fb_rdata_q   <= fb_rdata;
        blit_rdata_q <= blit_rdata;
        rast_rdata_q <= rast_rdata;
    end

    assign host_ready = bus_done;
    assign host_rdata = ({32{sel_q[0]}} & sys_rdata_q)
                      | ({32{sel_q[1]}} & mem_rdata_q)
                      | ({32{sel_q[2]}} & bist_rdata_q)
                      | ({32{sel_q[3]}} & fb_rdata_q)
                      | ({32{sel_q[4]}} & blit_rdata_q)
                      | ({32{sel_q[5]}} & rast_rdata_q);

    sys_regs #(.FT_LINK(FT_LINK)) u_sys_regs (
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
        .ft_rx_byte  (ft_rx_byte),
        .ft_tx_byte  (ft_tx_byte),
        .led_value   (led_value)
    );

    // ---- memory: five users, one SDRAM controller ------------------------------
    // rtl/mem/mem_arbiter.sv shares the controller, lowest port first:
    //   0  the display, which must have each line in time
    //   1  the self-test
    //   2  the PC
    //   3  the 2D accelerator
    //   4  the rasteriser
    // Two pipeline registers, each registered in both directions, keep the
    // logic between flip-flops short enough for a 10 ns clock. One sits
    // between the PC's requests and the arbiter: those come out of the bus
    // address decode late in the clock. The other sits between the arbiter
    // and the controller, whose "ready" depends on whether the request is for
    // the row it has open, and would otherwise reach back through the arbiter
    // to every user within the clock. Both pass a word per clock, so the
    // display and the self-test still get the controller's full speed.
    //
    // While a self-test runs, the PC's accesses are held back altogether, so
    // that it cannot change memory between the test's two passes. They are
    // held on both sides of the pipeline register: the bus access waits, and
    // a write that the PC finished just before starting the test, if it is
    // still in the register, is written after the test rather than during it.
    //
    // While the 2D accelerator or the rasteriser draws, the PC's accesses
    // wait as well, so the PC reads back what a command drew without asking
    // whether it is done. The other order holds too: the PC comes before
    // both in the arbiter, so a write the PC made before a command reaches
    // the memory before anything the command does.
    logic        mem_req_valid, mem_req_ready, mem_req_write, mem_rsp_valid;
    logic [23:0] mem_req_addr;
    logic [15:0] mem_req_wdata;

    logic        bist_busy, bist_req_valid, bist_req_ready, bist_req_write, bist_rsp_valid;
    logic [23:0] bist_req_addr;
    logic [15:0] bist_req_wdata;

    logic        fb_req_valid, fb_req_ready, fb_rsp_valid;
    logic [23:0] fb_req_addr;

    logic        blit_req_valid, blit_req_ready, blit_req_write, blit_rsp_valid;
    logic [23:0] blit_req_addr;
    logic [15:0] blit_req_wdata;

    logic        rast_req_valid, rast_req_ready, rast_req_write;
    logic [23:0] rast_req_addr;
    logic [15:0] rast_req_wdata;

    logic        pc_req_valid, pc_req_ready, pc_req_write;
    logic [23:0] pc_req_addr;
    logic [15:0] pc_req_wdata;
    logic        mem_pipe_ready;

    logic        sel_req_valid, sel_req_ready, sel_req_write, sel_req_same;
    logic [23:0] sel_req_addr;
    logic [15:0] sel_req_wdata;

    logic        req_valid, req_ready, req_write, req_same, rsp_valid, init_done;
    logic [23:0] req_addr;
    logic [15:0] req_wdata, rsp_rdata, user_rdata;

    /* verilator lint_off UNUSEDSIGNAL */
    logic [4:0]  arb_ready, arb_rsp_valid;
    /* verilator lint_on UNUSEDSIGNAL */
    assign fb_req_ready   = arb_ready[0];
    assign bist_req_ready = arb_ready[1];
    assign pc_req_ready   = arb_ready[2];
    assign blit_req_ready = arb_ready[3];
    assign rast_req_ready = arb_ready[4];
    assign fb_rsp_valid   = arb_rsp_valid[0];
    assign bist_rsp_valid = arb_rsp_valid[1];
    assign mem_rsp_valid  = arb_rsp_valid[2];
    assign blit_rsp_valid = arb_rsp_valid[3];

    // After a reset the start screen is written into the memory, on the PC's way there.
    // The PC's own accesses wait for that as well. The blitter's and the rasteriser's
    // come after it by themselves: the PC's port goes before theirs in the
    // arbiter, and there is a word of the picture at that port in every clock until all are
    // written, from long before a first command can have arrived. So nothing that a program does is painted over.
    logic        start_busy, start_done, start_valid;
    logic [23:0] start_addr;
    logic [15:0] start_data;

    if (START_SCREEN) begin : g_start
        if (H_ACTIVE != 640 || V_ACTIVE != 480) begin : g_check
            $error("vgafpga_core: the start screen is a picture of 320x240");
        end

        start_screen #(.AW(24)) u_start (
            .clk      (clk),
            .rst      (rst),
            .busy     (start_busy),
            .done     (start_done),
            .out_valid(start_valid),
            .out_ready(mem_pipe_ready),
            .out_addr (start_addr),
            .out_data (start_data)
        );

        logic begun;
        always_ff @(posedge clk) begin
            begun <= !rst && (begun || pc_req_valid);
            if (!rst && begun && start_busy) assert (pc_req_valid)
                else $error("a gap in the start screen's words: a command's could come between them");
        end
    end else begin : g_no_start
        assign {start_busy, start_done, start_valid, start_addr, start_data} = '0;
    end

    wire pc_hold = bist_busy || blit_busy || rast_busy || start_busy;
    assign mem_req_ready = mem_pipe_ready && !pc_hold;

    pipe_reg #(.WIDTH(1 + 24 + 16), .REGISTER_READY(1'b1)) u_pc_pipe (
        .clk      (clk),
        .rst      (rst),
        .in_data  (start_busy ? {1'b1, start_addr, start_data} : {mem_req_write, mem_req_addr, mem_req_wdata}),
        .in_valid (start_valid || (mem_req_valid && !pc_hold)),
        .in_ready (mem_pipe_ready),
        .out_data ({pc_req_write, pc_req_addr, pc_req_wdata}),
        .out_valid(pc_req_valid),
        .out_ready(pc_req_ready)
    );

    mem_arbiter #(.PORTS(5), .AW(24)) u_arbiter (
        .clk         (clk),
        .rst         (rst),
        .req_valid   ({rast_req_valid, blit_req_valid, pc_req_valid && !bist_busy, bist_req_valid, fb_req_valid}),
        .req_ready   (arb_ready),
        .req_write   ({rast_req_write, blit_req_write, pc_req_write, bist_req_write, 1'b0}),
        .req_addr    ({rast_req_addr, blit_req_addr, pc_req_addr, bist_req_addr, fb_req_addr}),
        .req_wdata   ({rast_req_wdata, blit_req_wdata, pc_req_wdata, bist_req_wdata, 16'h0000}),
        .rsp_valid   (arb_rsp_valid),
        .rsp_rdata   (user_rdata),
        .out_valid   (sel_req_valid),
        .out_ready   (sel_req_ready),
        .out_write   (sel_req_write),
        .out_addr    (sel_req_addr),
        .out_wdata   (sel_req_wdata),
        .in_rsp_valid(rsp_valid),
        .in_rsp_rdata(rsp_rdata)
    );

    // "The same row as the request before" is worked out here, where the
    // requests enter the stage, and goes through it with them.
    mem_same_row u_same_row (
        .clk  (clk),
        .valid(sel_req_valid),
        .ready(sel_req_ready),
        .row  (sel_req_addr[23:9]),
        .same (sel_req_same)
    );

    pipe_reg #(.WIDTH(1 + 1 + 24 + 16), .REGISTER_READY(1'b1)) u_req_pipe (
        .clk      (clk),
        .rst      (rst),
        .in_data  ({sel_req_same, sel_req_write, sel_req_addr, sel_req_wdata}),
        .in_valid (sel_req_valid),
        .in_ready (sel_req_ready),
        .out_data ({req_same, req_write, req_addr, req_wdata}),
        .out_valid(req_valid),
        .out_ready(req_ready)
    );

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
        .rsp_rdata(user_rdata),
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
        .rsp_rdata(user_rdata)
    );

    blitter #(.WIDTH(H_ACTIVE / 2), .HEIGHT(V_ACTIVE / 2), .AW(24)) u_blitter (
        .clk      (clk),
        .rst      (rst),
        .bus_valid(bus_valid && sel_blit && !blit_wait),
        .bus_write(bus_write),
        .bus_addr (bus_addr[7:0]),
        .bus_wdata(bus_wdata),
        .bus_ready(blit_ready),
        .bus_rdata(blit_rdata),
        .busy     (blit_busy),
        .req_valid(blit_req_valid),
        .req_ready(blit_req_ready),
        .req_write(blit_req_write),
        .req_addr (blit_req_addr),
        .req_wdata(blit_req_wdata),
        .rsp_valid(blit_rsp_valid),
        .rsp_rdata(user_rdata)
    );

    // Its depth buffer has one word for each pixel of the framebuffer.
    rasteriser #(
        .WIDTH      (H_ACTIVE / 2),
        .HEIGHT     (V_ACTIVE / 2),
        .AW         (24),
        .DEPTH_WORDS((H_ACTIVE / 2) * (V_ACTIVE / 2))
    ) u_rasteriser (
        .clk      (clk),
        .rst      (rst),
        .bus_valid(bus_valid && sel_rast && !rast_wait),
        .bus_write(bus_write),
        .bus_addr (bus_addr[7:0]),
        .bus_kind (rast_kind),
        .bus_wdata(bus_wdata),
        .bus_ready(rast_ready),
        .bus_rdata(rast_rdata),
        .busy     (rast_busy),
        .req_valid(rast_req_valid),
        .req_ready(rast_req_ready),
        .req_write(rast_req_write),
        .req_addr (rast_req_addr),
        .req_wdata(rast_req_wdata),
        .rsp_valid(arb_rsp_valid[4]),
        .rsp_rdata(user_rdata)
    );

    // The reset for the memory controller, a clock later than everybody else's and from a flip-flop
    // of its own. The controller is at the SDRAM's pins, the reset's synchroniser is where the PLLs are,
    // and the way across the chip and then through the controller's logic was the slowest path in
    // seven placements of 16. Whoever asks for memory does so from flip-flops that the reset has
    // cleared, so nobody asks in the clock in which the controller alone is still in reset.
    logic rst_mem;
    always_ff @(posedge clk) rst_mem <= rst;

    always_ff @(posedge clk) if (!rst) begin
        assert (!(rst_mem && req_valid))
            else $error("a request to the memory controller while it is still in reset");
    end

    sdram_ctrl #(
        .CLK_HZ     (CLK_HZ),
        .CAS_LATENCY(SDRAM_CAS_LATENCY),
        .READ_DELAY (SDRAM_READ_DELAY)
    ) u_sdram (
        .clk         (clk),
        .rst         (rst_mem),
        .req_valid   (req_valid),
        .req_ready   (req_ready),
        .req_write   (req_write),
        .req_addr    (req_addr),
        .req_same    (req_same),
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

    // ---- video: timing, test pattern, framebuffer -----------------------------
    // (The test pattern is what is shown with the framebuffer off, and until the start screen is
    // in the memory. It needs no memory, so it stays on the screen if that does not work.)
    logic        fb_show, fb_overrun;
    logic [23:0] fb_base;

    fb_regs #(.WIDTH(H_ACTIVE / 2), .HEIGHT(V_ACTIVE / 2), .AW(24)) u_fb_regs (
        .clk      (clk),
        .rst      (rst),
        .bus_valid(bus_valid && sel_fb),
        .bus_write(bus_write),
        .bus_addr (bus_addr[7:0]),
        .bus_wdata(bus_wdata),
        .bus_ready(fb_ready),
        .bus_rdata(fb_rdata),
        .start_there(start_done),
        .show     (fb_show),
        .base     (fb_base),
        .overrun  (fb_overrun)
    );

    logic [XW-1:0] x;
    logic [YW-1:0] y;
    logic          de, hsync, vsync;
    logic [7:0]    pattern_r, pattern_g, pattern_b;

    video_timing #(
        .H_ACTIVE(H_ACTIVE), .H_FP(H_FP), .H_SYNC(H_SYNC), .H_BP(H_BP),
        .V_ACTIVE(V_ACTIVE), .V_FP(V_FP), .V_SYNC(V_SYNC), .V_BP(V_BP)
    ) u_timing (
        .clk(clk_pix), .rst(rst_pix), .x(x), .y(y), .de(de), .hsync(hsync), .vsync(vsync)
    );

    test_pattern #(.H_ACTIVE(H_ACTIVE), .V_ACTIVE(V_ACTIVE), .XW(XW), .YW(YW)) u_pattern (
        .x(x), .y(y), .de(de), .r(pattern_r), .g(pattern_g), .b(pattern_b)
    );

    fb_scanout #(
        .H_ACTIVE(H_ACTIVE), .V_ACTIVE(V_ACTIVE), .V_TOTAL(V_TOTAL), .XW(XW), .YW(YW), .AW(24)
    ) u_scanout (
        .clk_sys  (clk),
        .rst_sys  (rst),
        .show     (fb_show),
        .base     (fb_base),
        .overrun  (fb_overrun),
        .req_valid(fb_req_valid),
        .req_ready(fb_req_ready),
        .req_addr (fb_req_addr),
        .rsp_valid(fb_rsp_valid),
        .rsp_rdata(user_rdata),
        .clk_pix  (clk_pix),
        .rst_pix  (rst_pix),
        .x        (x),
        .y        (y),
        .de       (de),
        .hsync    (hsync),
        .vsync    (vsync),
        .alt_r    (pattern_r),
        .alt_g    (pattern_g),
        .alt_b    (pattern_b),
        .r        (video_r),
        .g        (video_g),
        .b        (video_b),
        .de_out   (video_de),
        .hsync_out(video_hsync),
        .vsync_out(video_vsync)
    );
endmodule
