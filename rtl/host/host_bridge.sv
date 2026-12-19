// Host bridge: turns a stream of command bytes from the PC into reads and
// writes on a register bus, and sends read results back as bytes. It knows
// nothing about UARTs; any byte transport with valid/ready fits on either side.
//
// Commands (multi-byte fields are little-endian, low byte first):
//   'W' 0x57, address[2], data[4]   write a register, no reply
//   'R' 0x52, address[2]            read a register, reply is data[4]
// Any other byte where a command should start is ignored.
//
// If a command stops arriving half way (the PC program was interrupted, say),
// the bridge would stay out of step with the next one. So a gap of
// TIMEOUT_CLOCKS inside a command abandons it; a PC program that starts by
// staying quiet for that long always finds the bridge waiting for a command.
//
// Register bus: the bridge holds bus_valid with the request until the target
// answers bus_ready. For a read, bus_rdata is taken in that same clock.
module host_bridge #(
    parameter int unsigned TIMEOUT_CLOCKS = 2_500_000  // 100 ms at 25 MHz
) (
    input  logic        clk,
    input  logic        rst,        // synchronous, active high

    input  logic [7:0]  in_data,    // command bytes
    input  logic        in_valid,
    output logic        in_ready,

    output logic [7:0]  out_data,   // reply bytes
    output logic        out_valid,
    input  logic        out_ready,

    output logic        bus_valid,
    output logic        bus_write,  // 1 = write, 0 = read
    output logic [15:0] bus_addr,
    output logic [31:0] bus_wdata,
    input  logic        bus_ready,
    input  logic [31:0] bus_rdata
);
    localparam logic [7:0] OP_WRITE = 8'h57;  // 'W'
    localparam logic [7:0] OP_READ  = 8'h52;  // 'R'

    typedef enum logic [2:0] {
        S_OPCODE,  // waiting for a command byte
        S_ADDR,    // collecting 2 address bytes
        S_WDATA,   // collecting 4 data bytes (write only)
        S_BUS,     // request on the register bus
        S_RESP     // sending 4 reply bytes (read only)
    } state_t;

    state_t      state;
    logic [1:0]  idx;       // byte position inside the current field
    logic        is_write;
    logic [31:0] data;      // write data being collected, or reply being sent

    localparam int unsigned TW = $clog2(TIMEOUT_CLOCKS + 1);
    logic [TW-1:0] idle_clocks;

    assign in_ready  = (state == S_OPCODE) || (state == S_ADDR) || (state == S_WDATA);
    assign bus_valid = (state == S_BUS);
    assign bus_write = is_write;
    assign bus_wdata = data;
    assign out_valid = (state == S_RESP);
    assign out_data  = data[7:0];

    always_ff @(posedge clk) begin
        if (rst) begin
            state       <= S_OPCODE;
            idx         <= '0;
            is_write    <= 1'b0;
            idle_clocks <= '0;
        end else begin
            unique case (state)
                S_OPCODE: begin
                    idx <= '0;
                    if (in_valid && in_data == OP_WRITE) begin
                        is_write <= 1'b1;
                        state    <= S_ADDR;
                    end else if (in_valid && in_data == OP_READ) begin
                        is_write <= 1'b0;
                        state    <= S_ADDR;
                    end
                end

                S_ADDR: if (in_valid) begin
                    bus_addr <= {in_data, bus_addr[15:8]};  // low byte arrives first
                    idx      <= idx + 2'd1;
                    if (idx == 2'd1) begin
                        idx   <= '0;
                        state <= is_write ? S_WDATA : S_BUS;
                    end
                end

                S_WDATA: if (in_valid) begin
                    data <= {in_data, data[31:8]};
                    idx  <= idx + 2'd1;
                    if (idx == 2'd3) state <= S_BUS;
                end

                S_BUS: if (bus_ready) begin
                    if (is_write) begin
                        state <= S_OPCODE;
                    end else begin
                        data  <= bus_rdata;
                        idx   <= '0;
                        state <= S_RESP;
                    end
                end

                S_RESP: if (out_ready) begin
                    data <= {8'h00, data[31:8]};  // low byte goes first
                    idx  <= idx + 2'd1;
                    if (idx == 2'd3) state <= S_OPCODE;
                end

                default: state <= S_OPCODE;
            endcase

            // Abandon a command that stops arriving half way.
            if ((state == S_ADDR || state == S_WDATA) && !in_valid) begin
                if (idle_clocks == TW'(TIMEOUT_CLOCKS - 1)) begin
                    idle_clocks <= '0;
                    state       <= S_OPCODE;
                end else begin
                    idle_clocks <= idle_clocks + 1'b1;
                end
            end else begin
                idle_clocks <= '0;
            end
        end
    end

`ifdef FORMAL
    /* verilator lint_off PROCASSINIT */
    logic f_past_valid = 1'b0;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge clk) f_past_valid <= 1'b1;

    // Bookkeeping, independent of the logic above: the last six bytes taken in
    // (newest in the top byte), the opcode that started the current command,
    // and the value the bus returned for the current read.
    logic [47:0] f_hist;
    logic [7:0]  f_opcode;
    logic [31:0] f_rdata;

    always_ff @(posedge clk) begin
        if (in_valid && in_ready) f_hist <= {in_data, f_hist[47:8]};
        if (in_valid && in_ready && state == S_OPCODE) f_opcode <= in_data;
        if (bus_valid && bus_ready) f_rdata <= bus_rdata;
    end

    always_ff @(posedge clk) begin
        if (!f_past_valid) assume (rst);

        // Invariants: what must be true of the state in every clock.
        if (f_past_valid) begin
            assert (state <= S_RESP);
            assert (idle_clocks < TW'(TIMEOUT_CLOCKS));

            // Inside a command, is_write reflects the opcode that started it.
            if (state != S_OPCODE) begin
                assert (f_opcode == OP_WRITE || f_opcode == OP_READ);
                assert (is_write == (f_opcode == OP_WRITE));
            end

            // The fields collected so far are the bytes that arrived, in order.
            if (state == S_ADDR) begin
                assert (idx <= 2'd1);
                if (idx == 2'd1) assert (bus_addr[15:8] == f_hist[47:40]);
            end
            if (state == S_WDATA) begin
                assert (is_write);
                case (idx)
                    2'd0: assert (bus_addr == f_hist[47:32]);
                    2'd1: assert (bus_addr == f_hist[39:24] && data[31:24] == f_hist[47:40]);
                    2'd2: assert (bus_addr == f_hist[31:16] && data[31:16] == f_hist[47:32]);
                    2'd3: assert (bus_addr == f_hist[23:8]  && data[31:8]  == f_hist[47:24]);
                endcase
            end

            // The request on the bus is exactly what the PC sent.
            if (state == S_BUS &&  is_write) assert ({bus_wdata, bus_addr} == f_hist);
            if (state == S_BUS && !is_write) assert (bus_addr == f_hist[47:32]);

            // The reply bytes are the value the bus returned, low byte first.
            if (state == S_RESP) begin
                assert (!is_write);
                assert (out_data == f_rdata[8*idx+:8]);
                case (idx)
                    2'd0: assert (data == f_rdata);
                    2'd1: assert (data == {8'h00, f_rdata[31:8]});
                    2'd2: assert (data == {16'h0000, f_rdata[31:16]});
                    2'd3: assert (data == {24'h000000, f_rdata[31:24]});
                endcase
            end
        end

        // Handshake rule on both outputs: a request or a reply byte, once
        // offered, stays offered and unchanged until it is taken.
        if (f_past_valid && !$past(rst)) begin
            // The timeout measures silence: any byte offered restarts it.
            if ($past(in_valid)) assert (idle_clocks == '0);

            if ($past(bus_valid) && !$past(bus_ready)) begin
                assert (bus_valid);
                assert ({bus_write, bus_addr, bus_wdata} == $past({bus_write, bus_addr, bus_wdata}));
            end
            if ($past(out_valid) && !$past(out_ready)) begin
                assert (out_valid);
                assert (out_data == $past(out_data));
            end
        end

        // A write reaches the bus; the last byte of a read reply is sent; a
        // half-received command times out.
        cover (f_past_valid && bus_valid && bus_ready && bus_write);
        cover (f_past_valid && out_valid && out_ready && idx == 2'd3);
        cover (f_past_valid && !$past(rst) && $past(state) == S_WDATA && state == S_OPCODE);
    end
`endif
endmodule
