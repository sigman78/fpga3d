// SDRAM controller for a 16-bit single-data-rate SDRAM (256 Mbit, 4 banks x
// 8192 rows x 512 columns), one word per request.
//
// What an SDRAM needs from its controller:
//   - a start-up sequence after power-on (wait, precharge, refreshes, mode
//     register) before it stores anything;
//   - for every access: ACTIVATE a row, wait, READ or WRITE a column in that
//     row, wait, PRECHARGE (close the row), wait;
//   - an AUTO REFRESH command about every 7.8 microseconds, for ever, or the
//     stored charge leaks away;
//   - minimum times between all of these, given in the datasheet in
//     nanoseconds. The parameters below take those figures and the clock
//     frequency, and the controller works out the waits in clocks.
//
// User side: a request is taken when req_valid && req_ready. A write is
// complete at that moment as far as the user is concerned. A read answers
// later with rsp_valid for one clock; answers come in request order.
//
// Pin side: every output is a register, so the board wrapper can connect them
// straight to pads. A command the state machine decides on in one clock is on
// the pins in the next; all waits are counted the same way, so the offset
// cancels out. The data pins are split into out / output-enable / in; the
// board wrapper joins them into bidirectional pads. Read data is sampled
// READ_DELAY clocks after the READ command appears on this module's outputs.
// Wired straight to a chip whose clock is the inverse of clk, that is the CAS
// latency; a board wrapper that puts registers between this module and the
// pins, or whose pin delays are a large part of the clock period, needs more
// (see boards/ulx3s/sdram_pads.sv).
module sdram_ctrl #(
    parameter int unsigned CLK_HZ         = 25_000_000,
    parameter int unsigned CAS_LATENCY    = 2,        // 2 or 3: programmed into the chip
    parameter int unsigned READ_DELAY     = CAS_LATENCY,  // clocks from READ on the outputs to sampling the data
    // Datasheet minimums in nanoseconds: the worst case over the ISSI
    // IS42S16160-7 and Alliance AS4C16M16-7 / AS4C32M16-7 parts on ULX3S boards.
    parameter int unsigned T_INIT_NS      = 200_000,  // power-on to first command
    parameter int unsigned T_RC_NS        = 63,       // ACTIVATE or REFRESH to the next one
    parameter int unsigned T_RAS_NS       = 49,       // ACTIVATE to PRECHARGE
    parameter int unsigned T_RCD_NS       = 21,       // ACTIVATE to READ or WRITE
    parameter int unsigned T_RP_NS        = 21,       // PRECHARGE to the next command
    parameter int unsigned T_WR_NS        = 14,       // written data to PRECHARGE (2 clocks at least)
    parameter int unsigned T_MRD_NS       = 14,       // mode register to next command (2 clocks at least)
    parameter int unsigned T_REFI_NS      = 7_812,    // longest gap between refreshes: 64 ms / 8192 rows
    parameter int unsigned INIT_REFRESHES = 8         // datasheets ask for at least 2
) (
    input  logic        clk,
    input  logic        rst,          // synchronous, active high

    input  logic        req_valid,
    output logic        req_ready,
    input  logic        req_write,
    input  logic [23:0] req_addr,     // word address: {bank[1:0], row[12:0], column[8:0]}
    input  logic [15:0] req_wdata,
    output logic        rsp_valid,    // one clock per read
    output logic [15:0] rsp_rdata,
    output logic        init_done,    // start-up sequence finished

    output logic        sdram_csn,
    output logic        sdram_rasn,
    output logic        sdram_casn,
    output logic        sdram_wen,
    output logic [1:0]  sdram_ba,
    output logic [12:0] sdram_a,
    output logic [1:0]  sdram_dqm,
    output logic [15:0] sdram_dq_out,
    output logic        sdram_dq_oe,  // 1: drive sdram_dq_out onto the data pins
    input  logic [15:0] sdram_dq_in
);
    // ---- datasheet times as numbers of clocks ----------------------------------
    function automatic int unsigned ns_to_clocks(input int unsigned ns);  // rounded up
        return int'((longint'(ns) * longint'(CLK_HZ) + 64'sd999_999_999) / 64'sd1_000_000_000);
    endfunction

    function automatic int unsigned at_least(input int unsigned a, input int unsigned b);
        return (a > b) ? a : b;
    endfunction

    localparam int unsigned C_INIT = at_least(ns_to_clocks(T_INIT_NS), 1);
    localparam int unsigned C_RC   = at_least(ns_to_clocks(T_RC_NS), 1);
    localparam int unsigned C_RAS  = at_least(ns_to_clocks(T_RAS_NS), 1);
    localparam int unsigned C_RCD  = at_least(ns_to_clocks(T_RCD_NS), 1);
    localparam int unsigned C_RP   = at_least(ns_to_clocks(T_RP_NS), 1);
    localparam int unsigned C_WR   = at_least(ns_to_clocks(T_WR_NS), 2);
    localparam int unsigned C_MRD  = at_least(ns_to_clocks(T_MRD_NS), 2);

    // READ or WRITE to PRECHARGE: whatever is left of the ACTIVATE-to-PRECHARGE
    // time, and for a write also the write recovery time.
    localparam int unsigned C_RAS_LEFT = (C_RAS > C_RCD) ? C_RAS - C_RCD : 0;
    localparam int unsigned C_RD_PRE   = at_least(C_RAS_LEFT, 1);
    localparam int unsigned C_WR_PRE   = at_least(C_RAS_LEFT, C_WR);

    // Longest time from the ACTIVATE of one access until the next command may
    // start. A refresh that falls due during an access waits this long at most,
    // so the refresh timer is set that much short of the datasheet interval.
    localparam int unsigned C_ACCESS     = at_least(C_RCD + C_WR_PRE + C_RP, C_RC);
    localparam int unsigned C_REFI       = int'(longint'(T_REFI_NS) * longint'(CLK_HZ) / 64'sd1_000_000_000);
    localparam int unsigned C_REF_PERIOD = C_REFI - C_ACCESS;

    if (CAS_LATENCY != 2 && CAS_LATENCY != 3) begin : g_check_cl
        $error("sdram_ctrl: CAS_LATENCY must be 2 or 3");
    end
    if (READ_DELAY < 2) begin : g_check_rd
        $error("sdram_ctrl: READ_DELAY must be at least 2");
    end
    if (INIT_REFRESHES < 2) begin : g_check_init
        $error("sdram_ctrl: INIT_REFRESHES must be at least 2");
    end
    if (C_REFI < C_ACCESS + 2) begin : g_check_refresh
        $error("sdram_ctrl: clock too slow to keep up the refresh interval");
    end

    // ---- commands: {CS#, RAS#, CAS#, WE#} --------------------------------------
    localparam logic [3:0] CMD_NOP   = 4'b0111;
    localparam logic [3:0] CMD_ACT   = 4'b0011;  // ACTIVATE: open a row
    localparam logic [3:0] CMD_READ  = 4'b0101;
    localparam logic [3:0] CMD_WRITE = 4'b0100;
    localparam logic [3:0] CMD_PRE   = 4'b0010;  // PRECHARGE: close the row
    localparam logic [3:0] CMD_REF   = 4'b0001;  // AUTO REFRESH
    localparam logic [3:0] CMD_LMR   = 4'b0000;  // LOAD MODE REGISTER

    // Mode register: burst length 1, sequential, the chosen CAS latency.
    localparam logic [12:0] MODE = {6'b000000, 3'(CAS_LATENCY), 1'b0, 3'b000};

    // The command pins must say NOP from the moment the FPGA is configured,
    // before any clock or reset: all-zero would be LOAD MODE REGISTER.
    /* verilator lint_off PROCASSINIT */
    logic [3:0] cmd = CMD_NOP;
    /* verilator lint_on PROCASSINIT */
    assign {sdram_csn, sdram_rasn, sdram_casn, sdram_wen} = cmd;

    // ---- state ---------------------------------------------------------------
    typedef enum logic [2:0] {
        S_INIT,      // power-on wait, then PRECHARGE all
        S_INIT_REF,  // start-up refreshes, then the mode register
        S_IDLE,      // all rows closed: refresh, or start an access
        S_RW,        // row open, waiting to issue READ or WRITE
        S_PRE        // waiting to issue PRECHARGE
    } state_t;

    localparam int unsigned WW = $clog2(C_INIT + 1);
    localparam int unsigned RW = $clog2(C_RC + 1);
    localparam int unsigned GW = $clog2(at_least(C_RP, C_MRD) + 1);
    localparam int unsigned FW = $clog2(C_REF_PERIOD + 1);
    localparam int unsigned IW = $clog2(INIT_REFRESHES + 1);

    state_t        state;
    logic [WW-1:0] wait_cnt;   // clocks until this state issues its command
    logic [RW-1:0] rc_cnt;     // clocks until another ACTIVATE or REFRESH is allowed
    logic [GW-1:0] gap_cnt;    // clocks until the PRECHARGE or mode register has settled
    logic [FW-1:0] ref_cnt;    // clocks since the last REFRESH, stops at C_REF_PERIOD
    logic [IW-1:0] init_refs;  // start-up refreshes still to do

    logic          is_write;   // the access in progress
    logic [8:0]    col;
    logic [15:0]   wdata;

    // One bit per clock between a READ on the outputs and its data.
    logic [READ_DELAY-1:0] rd_pipe;

    wire refresh_due = (ref_cnt == FW'(C_REF_PERIOD));
    wire may_start   = (rc_cnt == '0) && (gap_cnt == '0);

    assign req_ready = (state == S_IDLE) && may_start && !refresh_due;

    always_ff @(posedge clk) begin
        // Unless a state says otherwise below: no command, data pins released,
        // no answer, and every timer moves on by one clock.
        cmd         <= CMD_NOP;
        sdram_dq_oe <= 1'b0;
        rsp_valid   <= 1'b0;
        if (wait_cnt != '0) wait_cnt <= wait_cnt - 1'b1;
        if (rc_cnt   != '0) rc_cnt   <= rc_cnt - 1'b1;
        if (gap_cnt  != '0) gap_cnt  <= gap_cnt - 1'b1;
        if (!refresh_due)   ref_cnt  <= ref_cnt + 1'b1;

        rd_pipe <= {rd_pipe[READ_DELAY-2:0], 1'b0};
        if (rd_pipe[READ_DELAY-1]) begin
            rsp_valid <= 1'b1;
            rsp_rdata <= sdram_dq_in;
        end

        if (rst) begin
            state     <= S_INIT;
            wait_cnt  <= WW'(C_INIT - 1);
            rc_cnt    <= '0;
            gap_cnt   <= '0;
            ref_cnt   <= '0;
            init_refs <= IW'(INIT_REFRESHES);
            init_done <= 1'b0;
            rd_pipe   <= '0;
            rsp_valid <= 1'b0;  // a read cut off by reset is not answered
            sdram_dqm <= 2'b11;
        end else begin
            unique case (state)
                S_INIT: if (wait_cnt == '0) begin
                    cmd         <= CMD_PRE;
                    sdram_a[10] <= 1'b1;  // all banks
                    gap_cnt     <= GW'(C_RP - 1);
                    state       <= S_INIT_REF;
                end

                S_INIT_REF: if (may_start) begin
                    if (init_refs != '0) begin
                        cmd       <= CMD_REF;
                        rc_cnt    <= RW'(C_RC - 1);
                        ref_cnt   <= '0;
                        init_refs <= init_refs - 1'b1;
                    end else begin
                        cmd       <= CMD_LMR;
                        sdram_ba  <= 2'b00;
                        sdram_a   <= MODE;
                        gap_cnt   <= GW'(C_MRD - 1);
                        sdram_dqm <= 2'b00;
                        init_done <= 1'b1;
                        state     <= S_IDLE;
                    end
                end

                S_IDLE: if (may_start) begin
                    if (refresh_due) begin
                        cmd     <= CMD_REF;
                        rc_cnt  <= RW'(C_RC - 1);
                        ref_cnt <= '0;
                    end else if (req_valid) begin
                        cmd      <= CMD_ACT;
                        sdram_ba <= req_addr[23:22];
                        sdram_a  <= req_addr[21:9];
                        is_write <= req_write;
                        col      <= req_addr[8:0];
                        wdata    <= req_wdata;
                        rc_cnt   <= RW'(C_RC - 1);
                        wait_cnt <= WW'(C_RCD - 1);
                        state    <= S_RW;
                    end
                end

                S_RW: if (wait_cnt == '0) begin
                    cmd          <= is_write ? CMD_WRITE : CMD_READ;
                    sdram_a      <= {4'b0000, col};  // A10 low: no automatic precharge
                    sdram_dq_out <= wdata;
                    sdram_dq_oe  <= is_write;
                    rd_pipe[0]   <= !is_write;
                    wait_cnt     <= is_write ? WW'(C_WR_PRE - 1) : WW'(C_RD_PRE - 1);
                    state        <= S_PRE;
                end

                S_PRE: if (wait_cnt == '0) begin
                    cmd         <= CMD_PRE;
                    sdram_a[10] <= 1'b1;  // all banks
                    gap_cnt     <= GW'(C_RP - 1);
                    state       <= S_IDLE;
                end

                default: state <= S_INIT;
            endcase
        end
    end

`ifdef FORMAL
    // The proof watches only the pins and the user ports, and keeps its own
    // record of how long ago each command was on the pins. Every rule below is
    // stated against that record, in the same clock counts the datasheet times
    // were turned into above; the cocotb test with the SDRAM model checks the
    // same rules a second time in nanoseconds.
    /* verilator lint_off PROCASSINIT */
    logic f_past_valid = 1'b0;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge clk) f_past_valid <= 1'b1;

    localparam int unsigned F_SAT = at_least(C_REFI, C_INIT) + 1;  // "long ago"
    localparam int unsigned FCW   = $clog2(F_SAT + 1);
    typedef logic [FCW-1:0] f_cnt_t;

    function automatic f_cnt_t f_next(input f_cnt_t c);
        return (c == f_cnt_t'(F_SAT)) ? c : c + 1'b1;
    endfunction

    // Clocks since: reset ended, and each command was last on the pins
    // (1 = in the previous clock). All stop counting at F_SAT.
    f_cnt_t f_age, f_act, f_pre, f_ref, f_lmr, f_wr;

    logic        f_open;        // a row is open
    logic        f_rw_done;     // the open row has had its READ or WRITE
    logic        f_pre_seen;    // start-up PRECHARGE has happened
    logic        f_ref_seen;    // at least one REFRESH has happened
    logic [1:0]  f_init_refs;   // REFRESH commands so far, counting up to 2
    logic        f_mode_set;    // mode register loaded: start-up complete
    logic [40:0] f_req;         // the last request taken: {write, addr, wdata}
    logic [READ_DELAY-1:0] f_rd_hist;  // READ was on the pins n+1 clocks ago

    wire        f_req_write = f_req[40];
    wire [23:0] f_req_addr  = f_req[39:16];
    wire [15:0] f_req_wdata = f_req[15:0];

    always_ff @(posedge clk) begin
        f_age <= f_next(f_age);
        f_act <= f_next(f_act);
        f_pre <= f_next(f_pre);
        f_ref <= f_next(f_ref);
        f_lmr <= f_next(f_lmr);
        f_wr  <= f_next(f_wr);
        f_rd_hist <= {f_rd_hist[READ_DELAY-2:0], cmd == CMD_READ};

        unique case (cmd)
            CMD_ACT: begin
                f_act     <= f_cnt_t'(1);
                f_open    <= 1'b1;
                f_rw_done <= 1'b0;
            end
            CMD_READ: f_rw_done <= 1'b1;
            CMD_WRITE: begin
                f_wr      <= f_cnt_t'(1);
                f_rw_done <= 1'b1;
            end
            CMD_PRE: begin
                f_pre      <= f_cnt_t'(1);
                f_open     <= 1'b0;
                f_pre_seen <= 1'b1;
            end
            CMD_REF: begin
                f_ref      <= f_cnt_t'(1);
                f_ref_seen <= 1'b1;
                if (f_init_refs != 2'd2) f_init_refs <= f_init_refs + 2'd1;
            end
            CMD_LMR: begin
                f_lmr      <= f_cnt_t'(1);
                f_mode_set <= 1'b1;
            end
            default: ;
        endcase

        if (req_valid && req_ready) f_req <= {req_write, req_addr, req_wdata};

        // Reset stands for a power cycle of the chip: the record starts afresh.
        if (rst) begin
            f_age       <= '0;
            f_act       <= f_cnt_t'(F_SAT);
            f_pre       <= f_cnt_t'(F_SAT);
            f_ref       <= f_cnt_t'(F_SAT);
            f_lmr       <= f_cnt_t'(F_SAT);
            f_wr        <= f_cnt_t'(F_SAT);
            f_open      <= 1'b0;
            f_rw_done   <= 1'b0;
            f_pre_seen  <= 1'b0;
            f_ref_seen  <= 1'b0;
            f_init_refs <= 2'd0;
            f_mode_set  <= 1'b0;
            f_rd_hist   <= '0;
        end
    end

    always_ff @(posedge clk) begin
        if (!f_past_valid) assume (rst);

        if (f_past_valid) begin
            // ---- the datasheet rules, one block per command on the pins --------
            if (cmd != CMD_NOP) begin
                assert (f_age >= f_cnt_t'(C_INIT));  // power-on wait
                assert (f_lmr >= f_cnt_t'(C_MRD));   // mode register settled
                assert (f_pre_seen || cmd == CMD_PRE);
            end

            unique case (cmd)
                CMD_NOP: ;
                CMD_ACT: begin
                    assert (f_mode_set && f_init_refs == 2'd2);
                    assert (!f_open);
                    assert (f_pre >= f_cnt_t'(C_RP));
                    assert (f_act >= f_cnt_t'(C_RC));
                    assert (f_ref >= f_cnt_t'(C_RC));
                end
                CMD_READ, CMD_WRITE: begin
                    assert (f_open && !f_rw_done);
                    assert (f_act >= f_cnt_t'(C_RCD));
                    assert (!sdram_a[10]);
                end
                CMD_PRE: begin
                    assert (sdram_a[10]);
                    if (f_open) begin
                        assert (f_rw_done);
                        assert (f_act >= f_cnt_t'(C_RAS));
                        assert (f_wr >= f_cnt_t'(C_WR));
                    end
                end
                CMD_REF: begin
                    assert (!f_open);
                    assert (f_pre >= f_cnt_t'(C_RP));
                    assert (f_act >= f_cnt_t'(C_RC));
                    assert (f_ref >= f_cnt_t'(C_RC));
                end
                CMD_LMR: begin
                    assert (!f_open && f_init_refs == 2'd2);
                    assert (f_pre >= f_cnt_t'(C_RP));
                    assert (f_ref >= f_cnt_t'(C_RC));
                    assert (sdram_ba == 2'b00 && sdram_a == MODE);
                end
                default: assert (0);  // no other command is ever issued
            endcase

            // The data pins are driven during a WRITE and at no other time.
            assert (sdram_dq_oe == (cmd == CMD_WRITE));

            // Refresh: once started up, never more than the datasheet interval
            // since the last one. A row is never left open for long either.
            if (f_mode_set) assert (f_ref <= f_cnt_t'(C_REFI));
            if (f_open) assert (f_act <= f_cnt_t'(C_RCD + C_WR_PRE));

            // ---- the request that was taken is the access that happens ---------
            if (cmd == CMD_ACT) assert ({sdram_ba, sdram_a} == f_req_addr[23:9]);
            if (cmd == CMD_READ || cmd == CMD_WRITE) begin
                assert ((cmd == CMD_WRITE) == f_req_write);
                assert (sdram_ba == f_req_addr[23:22]);
                assert (sdram_a[8:0] == f_req_addr[8:0]);
            end
            if (cmd == CMD_WRITE) assert (sdram_dq_out == f_req_wdata);

            // Every request taken starts exactly one access, and nothing else does.
            assert ((cmd == CMD_ACT) == $past(req_valid && req_ready && !rst));

            // A read is answered READ_DELAY clocks after READ was on the pins,
            // with what the data pins carried in the clock before the answer.
            assert (rsp_valid == f_rd_hist[READ_DELAY-1]);
            if (rsp_valid) assert (rsp_rdata == $past(sdram_dq_in));

            // ---- invariants: tie the controller's own timers to the record ------
            assert (state <= S_PRE);
            assert (rc_cnt  <= RW'(C_RC - 1));
            assert (gap_cnt <= GW'(at_least(C_RP, C_MRD) - 1));
            assert (ref_cnt <= FW'(C_REF_PERIOD));
            assert (init_refs <= IW'(INIT_REFRESHES));
            if (state == S_INIT) assert (wait_cnt <= WW'(C_INIT - 1));
            if (state == S_RW)   assert (wait_cnt <= WW'(C_RCD - 1));
            if (state == S_PRE)  assert (wait_cnt <= WW'(C_WR_PRE - 1));
            assert (f_age <= f_cnt_t'(F_SAT) && f_act <= f_cnt_t'(F_SAT) && f_pre <= f_cnt_t'(F_SAT));
            assert (f_ref <= f_cnt_t'(F_SAT) && f_lmr <= f_cnt_t'(F_SAT) && f_wr <= f_cnt_t'(F_SAT));
            if (f_mode_set) assert (f_ref_seen);

            // Where the state machine is in the start-up sequence matches what
            // has been seen on the pins (a command decided in the last clock is
            // on the pins now and enters the record one clock later).
            assert (f_init_refs <= 2'd2);
            if (state == S_INIT) assert (int'(f_age) + int'(wait_cnt) >= C_INIT - 1);
            if (state != S_INIT) begin
                assert (f_age >= f_cnt_t'(C_INIT));
                assert (f_pre_seen || cmd == CMD_PRE);
            end
            if (state == S_INIT_REF)
                assert (int'(f_init_refs) + int'(cmd == CMD_REF) >=
                        ((INIT_REFRESHES - int'(init_refs) < 2) ? INIT_REFRESHES - int'(init_refs) : 2));
            if (state == S_IDLE || state == S_RW || state == S_PRE) begin
                assert (f_init_refs == 2'd2);
                assert (f_mode_set || cmd == CMD_LMR);
            end

            // "A row is open" means the same to the state machine and the record.
            assert ((state == S_RW || state == S_PRE) == (f_open ? (cmd != CMD_PRE) : (cmd == CMD_ACT)));
            if (f_ref_seen && cmd != CMD_REF && !refresh_due) assert (f_ref == f_cnt_t'(ref_cnt));
        end

        // A read is answered; a write and a routine refresh happen; two
        // accesses follow each other as closely as the rules allow.
        cover (f_past_valid && rsp_valid);
        cover (f_past_valid && cmd == CMD_WRITE);
        cover (f_past_valid && f_mode_set && cmd == CMD_REF);
        cover (f_past_valid && f_mode_set && cmd == CMD_ACT && f_act == f_cnt_t'(C_ACCESS));
    end
`endif
endmodule
