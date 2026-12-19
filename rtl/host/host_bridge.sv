// Host bridge: turns a stream of command bytes from the PC into reads and
// writes on a register bus, and sends read results back as bytes. It knows
// nothing about UARTs; any byte transport with valid/ready fits on either side.
//
// Commands (multi-byte fields are little-endian, low byte first):
//   'W' 0x57, address[2], data[4]            write a register, no reply
//   'R' 0x52, address[2]                     read a register, reply is data[4]
//   'w' 0x77, address[2], n[2], n+1 x data[2]   write n+1 values to one register
//   'r' 0x72, address[2], n[2]                  read one register n+1 times,
//                                               reply is n+1 x data[2]
// Any other byte where a command should start is ignored.
//
// The block commands 'w' and 'r' repeat an access to the same register, 1 to
// 65536 times, with 16 bits per value: a write puts the value in the low half
// of the bus data with zeros above, a read returns the low half. They are for
// registers that mean something new on every access, such as the memory data
// register, which steps to the next memory word each time. A block costs 2
// bytes per value instead of 7.
//
// If a command stops arriving half way (the PC program was interrupted, say),
// the bridge would stay out of step with the next one. So a gap of
// TIMEOUT_CLOCKS inside a command abandons it; a PC program that starts by
// staying quiet for that long always finds the bridge waiting for a command.
// In a block write the values already written stay written.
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
    localparam logic [7:0] OP_WRITE       = 8'h57;  // 'W'
    localparam logic [7:0] OP_READ        = 8'h52;  // 'R'
    localparam logic [7:0] OP_BLOCK_WRITE = 8'h77;  // 'w'
    localparam logic [7:0] OP_BLOCK_READ  = 8'h72;  // 'r'

    typedef enum logic [2:0] {
        S_OPCODE,  // waiting for a command byte
        S_ADDR,    // collecting 2 address bytes
        S_COUNT,   // collecting 2 count bytes (block commands only)
        S_WDATA,   // collecting the bytes of one value to write: 4, or 2 in a block
        S_BUS,     // request on the register bus
        S_RESP     // sending the bytes of one value read: 4, or 2 in a block
    } state_t;

    state_t      state;
    logic [1:0]  idx;        // byte position inside the current field
    logic        is_write;
    logic        is_block;
    logic [15:0] remaining;  // block: accesses still to do after the current one
    logic [31:0] data;       // write data being collected, or reply being sent

    // Position of the last byte of a value: 4 bytes, or 2 in a block.
    wire [1:0] last_idx = is_block ? 2'd1 : 2'd3;

    localparam int unsigned TW = $clog2(TIMEOUT_CLOCKS + 1);
    logic [TW-1:0] idle_clocks;

    wire collecting = (state == S_ADDR) || (state == S_COUNT) || (state == S_WDATA);

    assign in_ready  = (state == S_OPCODE) || collecting;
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
            is_block    <= 1'b0;
            idle_clocks <= '0;
        end else begin
            unique case (state)
                S_OPCODE: begin
                    idx <= '0;
                    if (in_valid) begin
                        unique case (in_data)
                            OP_WRITE:       begin is_write <= 1'b1; is_block <= 1'b0; state <= S_ADDR; end
                            OP_READ:        begin is_write <= 1'b0; is_block <= 1'b0; state <= S_ADDR; end
                            OP_BLOCK_WRITE: begin is_write <= 1'b1; is_block <= 1'b1; state <= S_ADDR; end
                            OP_BLOCK_READ:  begin is_write <= 1'b0; is_block <= 1'b1; state <= S_ADDR; end
                            default:        ;  // not a command: ignored
                        endcase
                    end
                end

                S_ADDR: if (in_valid) begin
                    bus_addr <= {in_data, bus_addr[15:8]};  // low byte arrives first
                    idx      <= idx + 2'd1;
                    if (idx == 2'd1) begin
                        idx <= '0;
                        if (is_block)      state <= S_COUNT;
                        else if (is_write) state <= S_WDATA;
                        else               state <= S_BUS;
                    end
                end

                S_COUNT: if (in_valid) begin
                    remaining <= {in_data, remaining[15:8]};
                    idx       <= idx + 2'd1;
                    if (idx == 2'd1) begin
                        idx   <= '0;
                        state <= is_write ? S_WDATA : S_BUS;
                    end
                end

                S_WDATA: if (in_valid) begin
                    // A block value is 2 bytes, collected in the low half.
                    if (is_block) data <= {16'h0000, in_data, data[15:8]};
                    else          data <= {in_data, data[31:8]};
                    idx <= idx + 2'd1;
                    if (idx == last_idx) state <= S_BUS;
                end

                S_BUS: if (bus_ready) begin
                    idx <= '0;
                    if (!is_write) begin
                        data  <= bus_rdata;
                        state <= S_RESP;
                    end else if (is_block && remaining != '0) begin
                        remaining <= remaining - 1'b1;
                        state     <= S_WDATA;
                    end else begin
                        state <= S_OPCODE;
                    end
                end

                S_RESP: if (out_ready) begin
                    data <= {8'h00, data[31:8]};  // low byte goes first
                    idx  <= idx + 2'd1;
                    if (idx == last_idx) begin
                        idx <= '0;
                        if (is_block && remaining != '0) begin
                            remaining <= remaining - 1'b1;
                            state     <= S_BUS;
                        end else begin
                            state <= S_OPCODE;
                        end
                    end
                end

                default: state <= S_OPCODE;
            endcase

            // Abandon a command that stops arriving half way.
            if (collecting && !in_valid) begin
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

    // Bookkeeping, independent of the logic above. It reads the command the
    // way the protocol defines it, by counting bytes from the opcode:
    //   f_hist    the last six bytes taken in (newest in the top byte)
    //   f_opcode  the byte that started the current command
    //   f_pos     bytes taken since that opcode, stopping at 7
    //   f_addr    bytes 1 and 2 after the opcode
    //   f_count   bytes 3 and 4 after the opcode (the count of a block command)
    //   f_done    bus accesses completed in the current command
    //   f_rdata   the value the bus returned last
    logic [47:0] f_hist;
    logic [7:0]  f_opcode;
    logic [2:0]  f_pos;
    logic [15:0] f_addr, f_count;
    logic [16:0] f_done;
    logic [31:0] f_rdata;

    wire f_take     = in_valid && in_ready;
    wire f_is_write = (f_opcode == OP_WRITE) || (f_opcode == OP_BLOCK_WRITE);
    wire f_is_block = (f_opcode == OP_BLOCK_WRITE) || (f_opcode == OP_BLOCK_READ);
    // Bus accesses the current command is to make in all.
    wire [16:0] f_total = f_is_block ? 17'(f_count) + 17'd1 : 17'd1;

    always_ff @(posedge clk) begin
        if (f_take) f_hist <= {in_data, f_hist[47:8]};
        if (f_take && state == S_OPCODE) begin
            f_opcode <= in_data;
            f_pos    <= '0;
            f_done   <= '0;
        end else if (f_take) begin
            if (f_pos != 3'd7) f_pos <= f_pos + 3'd1;
            unique case (f_pos)
                3'd0:    f_addr[7:0]   <= in_data;
                3'd1:    f_addr[15:8]  <= in_data;
                3'd2:    f_count[7:0]  <= in_data;
                3'd3:    f_count[15:8] <= in_data;
                default: ;
            endcase
        end
        if (bus_valid && bus_ready) begin
            f_rdata <= bus_rdata;
            f_done  <= f_done + 17'd1;
        end
    end

    always_ff @(posedge clk) begin
        if (!f_past_valid) assume (rst);

        // Invariants: what must be true of the state in every clock.
        if (f_past_valid) begin
            assert (state <= S_RESP);
            assert (idle_clocks < TW'(TIMEOUT_CLOCKS));

            // Inside a command, the two flags reflect the opcode that started it.
            if (state != S_OPCODE) begin
                assert (f_opcode == OP_WRITE || f_opcode == OP_READ ||
                        f_opcode == OP_BLOCK_WRITE || f_opcode == OP_BLOCK_READ);
                assert (is_write == f_is_write);
                assert (is_block == f_is_block);
            end

            // The address and count are collected from the bytes that carry them.
            if (state == S_ADDR) begin
                assert (idx <= 2'd1);
                assert (f_pos == 3'(idx));
                assert (f_done == '0);
                if (idx == 2'd1) assert (bus_addr[15:8] == f_addr[7:0] && f_addr[7:0] == f_hist[47:40]);
            end
            if (state == S_COUNT) begin
                assert (is_block);
                assert (idx <= 2'd1);
                assert (f_pos == 3'd2 + 3'(idx));
                assert (f_done == '0);
                if (idx == 2'd1) assert (remaining[15:8] == f_count[7:0]);
            end

            // From then on the address on the bus is the one that was sent.
            if (state == S_COUNT || state == S_WDATA || state == S_BUS || state == S_RESP)
                assert (bus_addr == f_addr);

            // In a block, past the count: no more header bytes to come, and
            // the accesses done plus those still to do are what was asked for.
            // (`remaining` does not count the access being worked on.)
            if (is_block && (state == S_WDATA || state == S_BUS || state == S_RESP)) begin
                assert (f_pos >= 3'd4);
                assert (17'(remaining) + f_done + 17'd1 == f_total + 17'(state == S_RESP));
            end

            if (state == S_WDATA) begin
                assert (is_write);
                if (is_block) begin
                    assert (idx <= 2'd1);
                    if (idx == 2'd1) assert (data[15:8] == f_hist[47:40]);
                end else begin
                    assert (f_pos == 3'd2 + 3'(idx));
                    assert (f_done == '0);
                    case (idx)
                        2'd0: assert (bus_addr == f_hist[47:32]);
                        2'd1: assert (bus_addr == f_hist[39:24] && data[31:24] == f_hist[47:40]);
                        2'd2: assert (bus_addr == f_hist[31:16] && data[31:16] == f_hist[47:32]);
                        2'd3: assert (bus_addr == f_hist[23:8]  && data[31:8]  == f_hist[47:24]);
                    endcase
                end
            end

            // The request on the bus is exactly what the PC sent.
            if (state == S_BUS) begin
                if (!is_block) assert (f_done == '0);
                if (!is_block &&  is_write) assert ({bus_wdata, bus_addr} == f_hist);
                if (!is_block && !is_write) assert (bus_addr == f_hist[47:32]);
                // A block value: the last two bytes, in the low half, zeros above.
                if (is_block && is_write) assert (bus_wdata == {16'h0000, f_hist[47:32]});
            end

            // The reply bytes are the value the bus returned, low byte first:
            // all four, or the low two in a block.
            if (state == S_RESP) begin
                assert (!is_write);
                assert (idx <= (f_is_block ? 2'd1 : 2'd3));
                if (!is_block) assert (f_done == 17'd1);
                assert (out_data == f_rdata[8*idx+:8]);
                case (idx)
                    2'd0: assert (data == f_rdata);
                    2'd1: assert (data == {8'h00, f_rdata[31:8]});
                    2'd2: assert (data == {16'h0000, f_rdata[31:16]});
                    2'd3: assert (data == {24'h000000, f_rdata[31:24]});
                endcase
            end
        end

        if (f_past_valid && !$past(rst)) begin
            // The timeout measures silence: any byte offered restarts it.
            if ($past(in_valid)) assert (idle_clocks == '0);

            // A command that ends from the bus or reply side (the only other
            // way out is the timeout, while bytes are awaited) has made
            // exactly the accesses asked for: one, or the count of the block.
            if (($past(state) == S_BUS || $past(state) == S_RESP) && state == S_OPCODE)
                assert (f_done == f_total);

            // A value read is sent whole: the reply ends after its fourth
            // byte, or after its second in a block.
            if ($past(state) == S_RESP && state != S_RESP)
                assert ($past(idx) == (f_is_block ? 2'd1 : 2'd3));

            // Handshake rule on both outputs: a request or a reply byte, once
            // offered, stays offered and unchanged until it is taken.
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
        cover (f_past_valid && bus_valid && bus_ready && bus_write && !is_block);
        cover (f_past_valid && out_valid && out_ready && idx == 2'd3);
        cover (f_past_valid && !$past(rst) && $past(state) == S_WDATA && state == S_OPCODE && !is_block);
        // A block write of three values and a block read of two run to the
        // end; a block write is abandoned after its first value.
        cover (f_past_valid && !$past(rst) && $past(state) == S_BUS && state == S_OPCODE
               && is_block && is_write && f_count == 16'd2);
        cover (f_past_valid && !$past(rst) && $past(state) == S_RESP && state == S_OPCODE
               && is_block && f_count == 16'd1);
        cover (f_past_valid && !$past(rst) && $past(state) == S_WDATA && state == S_OPCODE
               && is_block && f_done == 17'd1);
    end
`endif
endmodule
