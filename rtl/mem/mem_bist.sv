// Memory self-test: fills the memory with a pseudo-random sequence, reads it
// all back and counts the words that differ. It runs at the full speed of the
// SDRAM controller, so it covers the whole 32 MB in a few seconds, which the
// PC link cannot; that makes it the tool for checking pin timing.
//
//   +0x00 BIST_CTRL    write [0]=1: start a run (ignored while one is running)
//                      read  [0] running, [1] a run has finished, [2] that run found errors
//   +0x04 BIST_END     read/write  [24:0] the run covers word addresses 0 .. BIST_END-1
//   +0x08 BIST_SEED    read/write  [15:0] start value of the sequence
//   +0x0C BIST_ERRORS  read only   [24:0] words that read back wrong
//   +0x10 BIST_ADDR    read only   [23:0] address of the first wrong word
//   +0x14 BIST_DATA    read only   [31:16] expected, [15:0] read, for that word
//
// Keep this table in step with sw/host/hostlink.py.
//
// The sequence is a 16-bit linear-feedback shift register stepped once per
// word. Its period is 65535, which is no multiple of a row or bank size, so
// two addresses that differ in one address bit never hold the same value and a
// stuck address line shows up as well as a stuck data line.
module mem_bist #(
    parameter int unsigned AW = 24
) (
    input  logic          clk,
    input  logic          rst,        // synchronous, active high

    input  logic          bus_valid,  // already qualified with this target's address range
    input  logic          bus_write,
    input  logic [7:0]    bus_addr,
    input  logic [31:0]   bus_wdata,
    output logic          bus_ready,
    output logic [31:0]   bus_rdata,

    output logic          busy,       // a run is in progress: this module owns the memory

    // To the SDRAM controller
    output logic          req_valid,
    input  logic          req_ready,
    output logic          req_write,
    output logic [AW-1:0] req_addr,
    output logic [15:0]   req_wdata,
    input  logic          rsp_valid,
    input  logic [15:0]   rsp_rdata
);
    localparam logic [7:0] A_CTRL   = 8'h00;
    localparam logic [7:0] A_END    = 8'h04;
    localparam logic [7:0] A_SEED   = 8'h08;
    localparam logic [7:0] A_ERRORS = 8'h0C;
    localparam logic [7:0] A_ADDR   = 8'h10;
    localparam logic [7:0] A_DATA   = 8'h14;

    function automatic logic [15:0] lfsr_next(input logic [15:0] v);
        return {1'b0, v[15:1]} ^ (v[0] ? 16'hB400 : 16'h0000);
    endfunction

    typedef enum logic [1:0] {
        S_IDLE,
        S_FILL,   // write every word
        S_CHECK   // read every word and compare
    } state_t;

    state_t        state;
    logic          finished;
    logic [AW:0]   end_addr;    // one past the last address
    logic [15:0]   seed;

    logic [AW:0]   next_addr;   // next address to request
    logic          ask;         // there is a next address to request in this pass
    logic [15:0]   next_data;   // sequence value for next_addr (fill pass)
    logic [AW:0]   check_addr;  // address of the next answer to arrive
    logic [15:0]   check_data;  // sequence value expected for check_addr

    logic [AW:0]   errors;
    logic [AW-1:0] fail_addr;
    logic [15:0]   fail_expected, fail_read;

    assign busy      = (state != S_IDLE);
    // `ask` is a register, kept in step with next_addr, so that req_valid does
    // not have a 25-bit comparison in front of it: other users' "ready" depends
    // on it through the arbiter.
    assign req_valid = busy && ask;
    assign req_write = (state == S_FILL);
    assign req_addr  = next_addr[AW-1:0];
    assign req_wdata = next_data;

    wire start = bus_valid && bus_write && (bus_addr == A_CTRL) && bus_wdata[0] && !busy;

    always_ff @(posedge clk) begin
        if (rst) begin
            state    <= S_IDLE;
            finished <= 1'b0;
            end_addr <= (AW + 1)'(1) << AW;
            seed     <= 16'hACE1;
            errors   <= '0;
        end else begin
            if (bus_valid && bus_write && !busy) begin
                if (bus_addr == A_END)  end_addr <= bus_wdata[AW:0];
                if (bus_addr == A_SEED) seed     <= bus_wdata[15:0];
            end

            if (req_valid && req_ready) begin
                next_addr <= next_addr + 1'b1;
                next_data <= lfsr_next(next_data);
                ask       <= (next_addr + 1'b1 != end_addr);
            end

            unique case (state)
                S_IDLE: if (start) begin
                    state      <= S_FILL;
                    finished   <= 1'b0;
                    errors     <= '0;
                    next_addr  <= '0;
                    next_data  <= seed;
                    ask        <= (end_addr != '0);
                end

                S_FILL: if (!ask) begin
                    state      <= S_CHECK;
                    next_addr  <= '0;
                    ask        <= (end_addr != '0);
                    check_addr <= '0;
                    check_data <= seed;
                end

                S_CHECK: begin
                    if (rsp_valid) begin
                        check_addr <= check_addr + 1'b1;
                        check_data <= lfsr_next(check_data);
                        if (rsp_rdata != check_data) begin
                            errors <= errors + 1'b1;
                            if (errors == '0) begin
                                fail_addr     <= check_addr[AW-1:0];
                                fail_expected <= check_data;
                                fail_read     <= rsp_rdata;
                            end
                        end
                    end
                    if (check_addr == end_addr) begin
                        state    <= S_IDLE;
                        finished <= 1'b1;
                    end
                end

                default: state <= S_IDLE;
            endcase
        end
    end

    assign bus_ready = 1'b1;

    always_comb begin
        unique case (bus_addr)
            A_CTRL:   bus_rdata = {29'd0, finished && (errors != '0), finished, busy};
            A_END:    bus_rdata = 32'(end_addr);
            A_SEED:   bus_rdata = {16'd0, seed};
            A_ERRORS: bus_rdata = 32'(errors);
            A_ADDR:   bus_rdata = 32'(fail_addr);
            A_DATA:   bus_rdata = {fail_expected, fail_read};
            default:  bus_rdata = '0;
        endcase
    end

    wire _unused = &{1'b0, bus_wdata[31:AW+1]};
endmodule
