// SDRAM controller for a 16-bit single-data-rate SDRAM (256 Mbit, 4 banks x
// 8192 rows x 512 columns).
//
// What an SDRAM needs from its controller:
//   - a start-up sequence after power-on (wait, precharge, refreshes, mode
//     register) before it stores anything;
//   - for an access: ACTIVATE a row, wait, then READ or WRITE columns of that
//     row, one per clock if wanted, and in the end PRECHARGE (close the row)
//     and wait, before another row can be opened;
//   - an AUTO REFRESH command about every 7.8 microseconds, for ever, or the
//     stored charge leaks away; all rows must be closed for it;
//   - minimum times between all of these, given in the datasheet in
//     nanoseconds. The parameters below take those figures and the clock
//     frequency, and the controller works out the waits in clocks.
//
// User side: one request per word; a request is taken when req_valid &&
// req_ready. A write is complete at that moment as far as the user is
// concerned. A read answers later with rsp_valid for one clock; answers come
// in request order, and several reads can be on their way at once.
//
// Speed: the controller leaves a row open after an access. A request for the
// same row (address bits 23:9 equal) is then taken at once and is on the pins
// in the next clock, so a run of requests within a row moves one word per
// clock, reads and writes mixed. A request for another row waits while the
// open row is closed and the new one opened: 8 clocks at 100 MHz. An open row
// is also closed when a refresh falls due. The user does nothing special for
// any of this; sequential addresses are simply fast. (The chip is left in its
// "burst length 1" mode: every word has its own READ or WRITE command.)
//
// Going from reading to writing costs a pause: the chip is still driving read
// data onto the data pins for some clocks after a READ, and a WRITE must wait
// until they are free. Going from writing to reading costs nothing.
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
    parameter int unsigned T_RAS_NS       = 49,       // ACTIVATE to PRECHARGE, at least
    parameter int unsigned T_RAS_MAX_NS   = 100_000,  // ACTIVATE to PRECHARGE, at most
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
    input  logic        req_same,     // bank and row are those of the request taken before this one
                                      //   (rtl/mem/mem_same_row.sv; a promise, see below)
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

    // READ to the next WRITE. The chip drives the data pins for one clock per
    // READ, and the controller samples them READ_DELAY clocks after the READ
    // left its outputs. Two clocks more, and the chip has let go of the pins
    // before a WRITE drives them, with a clock to spare, whether the chip is
    // wired directly or through pin registers.
    localparam int unsigned C_TURN = READ_DELAY + 2;

    // ACTIVATE to the first READ or WRITE of the row: tRCD, or longer if that
    // access is a WRITE which must still wait for the READs of the row before.
    // The last of those was at least one clock before the PRECHARGE, which was
    // C_RP before this ACTIVATE.
    localparam int unsigned C_FIRST = at_least(C_RCD, (C_TURN > C_RP + 1) ? C_TURN - C_RP - 1 : 0);

    // Longest time from an ACTIVATE until a REFRESH can follow, if nothing but
    // that row's first access is done: the access, then tRAS and the write
    // recovery time, the PRECHARGE and tRP; and tRC in any case. A refresh
    // that falls due waits this long at most, so the refresh timer is set
    // that much short of the datasheet interval.
    localparam int unsigned C_ACCESS     = at_least(at_least(C_FIRST + C_WR, C_RAS) + C_RP, C_RC);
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
    // A row stays open from one refresh to the next at most.
    if (T_REFI_NS > T_RAS_MAX_NS) begin : g_check_ras_max
        $error("sdram_ctrl: refresh interval longer than a row may stay open");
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
    typedef enum logic [1:0] {
        S_INIT,      // power-on wait, then PRECHARGE all
        S_INIT_REF,  // start-up refreshes, then the mode register
        S_IDLE,      // all rows closed: refresh, or open a row for a request
        S_OPEN       // a row is open: READ and WRITE in it, then PRECHARGE
    } state_t;

    localparam int unsigned WW = $clog2(C_INIT + 1);
    localparam int unsigned RW = $clog2(C_RC + 1);
    localparam int unsigned GW = $clog2(at_least(C_RP, C_MRD) + 1);
    localparam int unsigned FW = $clog2(C_REF_PERIOD + 1);
    localparam int unsigned IW = $clog2(INIT_REFRESHES + 1);
    localparam int unsigned AW = $clog2(C_RAS + 1);
    localparam int unsigned DW = $clog2(C_WR + 1);
    localparam int unsigned TW = $clog2(C_TURN + 1);

    state_t        state;
    logic [WW-1:0] wait_cnt;   // clocks until the power-on wait, or tRCD, is over
    logic [RW-1:0] rc_cnt;     // clocks until another ACTIVATE or REFRESH is allowed
    logic [GW-1:0] gap_cnt;    // clocks until the PRECHARGE or mode register has settled
    logic [AW-1:0] ras_cnt;    // clocks until the open row may be closed (tRAS)
    logic [DW-1:0] wr_cnt;     // clocks until the last WRITE allows a PRECHARGE
    logic [TW-1:0] turn_cnt;   // clocks until the last READ allows a WRITE
    logic [FW-1:0] ref_cnt;    // clocks since the last REFRESH, stops at C_REF_PERIOD
    logic [IW-1:0] init_refs;  // start-up refreshes still to do

    /* verilator lint_off UNUSEDSIGNAL */
    logic [14:0]   open_row;   // {bank, row} of the open row: for the proof, nothing here reads it
    /* verilator lint_on UNUSEDSIGNAL */
    logic          pend;       // the request the row was opened for has yet to be done
    logic          is_write;   // that request
    logic [8:0]    col;
    logic [15:0]   wdata;

    // One bit per clock between a READ on the outputs and its data.
    logic [READ_DELAY-1:0] rd_pipe;

    // A refresh is due: ref_cnt has reached C_REF_PERIOD. A flip-flop that is
    // set in the clock the counter gets there, not a comparison of the
    // counter: this decides `req_ready`, which half the design waits for, and
    // the comparison in front of it was the slowest path of some placements.
    logic refresh_due;
    wire may_start   = (rc_cnt == '0) && (gap_cnt == '0);
    wire turn_ok     = (turn_cnt == '0);

    // A request for the open row is taken at once, unless the row's first
    // access is still waiting, a refresh is due, or it is a write and read
    // data is still on its way.
    //
    // "For the open row": the open row is the row of the request taken last
    // (that one either opened it or was for it), so the request is for the
    // open row exactly when it is for the same row as the one before, and
    // that the user says with it, as `req_same`. Comparing the request's row
    // with open_row here says the same, 15 bits and three logic levels
    // later, at the start of the way to `req_ready`.
    wire hit      = req_same;

    // What the user promises (rtl/common/promise.sv): `req_same` is true.
    logic [14:0] f_before;   // the row of the request taken last,
    logic        f_have;     //   if there was one since reset

    always_ff @(posedge clk) begin
        if (rst) f_have <= 1'b0;
        else if (req_valid && req_ready) begin
            f_before <= req_addr[23:9];
            f_have   <= 1'b1;
        end
    end

    promise same_row_said_right (.clk, .rst, .kept(!(req_valid && f_have) || req_same == (req_addr[23:9] == f_before)));
    wire take_hit = (state == S_OPEN) && !pend && hit && !refresh_due && (!req_write || turn_ok);

    assign req_ready = ((state == S_IDLE) && may_start && !refresh_due) || take_hit;

    // The READ or WRITE to issue in this clock, if any: the access the row was
    // opened for, once tRCD is over, or a request just taken.
    wire        go_pend  = pend && (wait_cnt == '0) && (!is_write || turn_ok);
    wire        go       = (state == S_OPEN) && (go_pend || (req_valid && take_hit));
    wire        go_write = pend ? is_write : req_write;
    wire [8:0]  go_col   = pend ? col      : req_addr[8:0];
    wire [15:0] go_wdata = pend ? wdata    : req_wdata;

    // The open row is in the way: a refresh is due, or a request is waiting
    // for another row. It can be closed once tRAS and the write recovery time
    // are over. (After a READ, one clock is enough, and that much has always
    // passed: a READ decided in the last clock is on the pins in this one.)
    wire close    = !pend && (refresh_due || (req_valid && !hit));
    wire close_ok = (ras_cnt == '0) && (wr_cnt == '0);

    always_ff @(posedge clk) begin
        // Unless a state says otherwise below: no command, data pins released,
        // no answer, and every timer moves on by one clock.
        cmd         <= CMD_NOP;
        sdram_dq_oe <= 1'b0;
        rsp_valid   <= 1'b0;
        if (wait_cnt != '0) wait_cnt <= wait_cnt - 1'b1;
        if (rc_cnt   != '0) rc_cnt   <= rc_cnt - 1'b1;
        if (gap_cnt  != '0) gap_cnt  <= gap_cnt - 1'b1;
        if (ras_cnt  != '0) ras_cnt  <= ras_cnt - 1'b1;
        if (wr_cnt   != '0) wr_cnt   <= wr_cnt - 1'b1;
        if (turn_cnt != '0) turn_cnt <= turn_cnt - 1'b1;
        if (!refresh_due) begin
            ref_cnt     <= ref_cnt + 1'b1;
            refresh_due <= (ref_cnt == FW'(C_REF_PERIOD - 1));
        end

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
            ras_cnt   <= '0;
            wr_cnt    <= '0;
            turn_cnt  <= '0;
            ref_cnt   <= '0;
            refresh_due <= 1'b0;
            init_refs <= IW'(INIT_REFRESHES);
            init_done <= 1'b0;
            pend      <= 1'b0;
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
                        refresh_due <= 1'b0;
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
                        refresh_due <= 1'b0;
                    end else if (req_valid) begin
                        cmd      <= CMD_ACT;
                        sdram_ba <= req_addr[23:22];
                        sdram_a  <= req_addr[21:9];
                        open_row <= req_addr[23:9];
                        pend     <= 1'b1;
                        is_write <= req_write;
                        col      <= req_addr[8:0];
                        wdata    <= req_wdata;
                        rc_cnt   <= RW'(C_RC - 1);
                        ras_cnt  <= AW'(C_RAS - 1);
                        wait_cnt <= WW'(C_RCD - 1);
                        state    <= S_OPEN;
                    end
                end

                S_OPEN: begin
                    // The address and data pins are loaded in every clock of
                    // this state, with what a READ, WRITE or PRECHARGE would
                    // need; only the command waits for the decision whether
                    // there is one. With no command the memory does not look
                    // at them. (Loaded only with `go`, the pins' flip-flops
                    // were the end of the design's slowest path: row
                    // comparison, hit, go, and then 29 enables and resets.)
                    // A10: low for a READ or WRITE (no automatic precharge),
                    // high for a PRECHARGE (all banks). Nothing is pending
                    // and the request is not for this row, or a refresh is
                    // due: then the command, if any, is a PRECHARGE.
                    sdram_a      <= {2'b00, !pend && (refresh_due || !hit), 1'b0, go_col};
                    sdram_dq_out <= go_wdata;
                    if (go) begin
                        cmd         <= go_write ? CMD_WRITE : CMD_READ;
                        sdram_dq_oe <= go_write;
                        rd_pipe[0]  <= !go_write;
                        pend        <= 1'b0;
                        if (go_write) wr_cnt   <= DW'(C_WR - 1);
                        else          turn_cnt <= TW'(C_TURN - 1);
                    end else if (close && close_ok) begin
                        cmd     <= CMD_PRE;
                        gap_cnt <= GW'(C_RP - 1);
                        state   <= S_IDLE;
                    end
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

    // Shortest time from one ACTIVATE to the next: a READ, then another row.
    localparam int unsigned C_CYCLE = at_least(at_least(C_RCD + 1, C_RAS) + C_RP, C_RC);

    localparam int unsigned F_SAT = at_least(C_REFI, C_INIT) + 1;  // "long ago"
    localparam int unsigned FCW   = $clog2(F_SAT + 1);
    typedef logic [FCW-1:0] f_cnt_t;

    function automatic f_cnt_t f_next(input f_cnt_t c);
        return (c == f_cnt_t'(F_SAT)) ? c : c + 1'b1;
    endfunction

    // Clocks since: reset ended, and each command was last on the pins
    // (1 = in the previous clock). All stop counting at F_SAT.
    f_cnt_t f_age, f_act, f_pre, f_ref, f_lmr, f_wr, f_rd;

    logic        f_open;        // a row is open
    logic [14:0] f_row;         // which: {bank, row} of the last ACTIVATE
    logic        f_pend;        // the open row has not had its first READ or WRITE yet
    logic        f_pre_seen;    // start-up PRECHARGE has happened
    logic        f_ref_seen;    // at least one REFRESH has happened
    logic [1:0]  f_init_refs;   // REFRESH commands so far, counting up to 2
    logic        f_mode_set;    // mode register loaded: start-up complete
    logic [40:0] f_req;         // the last request taken: {write, addr, wdata}
    logic [READ_DELAY-1:0] f_rd_hist;  // READ was on the pins n+1 clocks ago

    wire        f_req_write = f_req[40];
    wire [23:0] f_req_addr  = f_req[39:16];
    wire [15:0] f_req_wdata = f_req[15:0];

    wire f_taken = req_valid && req_ready && !rst;
    wire f_rw    = (cmd == CMD_READ) || (cmd == CMD_WRITE);

    always_ff @(posedge clk) begin
        f_age <= f_next(f_age);
        f_act <= f_next(f_act);
        f_pre <= f_next(f_pre);
        f_ref <= f_next(f_ref);
        f_lmr <= f_next(f_lmr);
        f_wr  <= f_next(f_wr);
        f_rd  <= f_next(f_rd);
        f_rd_hist <= {f_rd_hist[READ_DELAY-2:0], cmd == CMD_READ};

        unique case (cmd)
            CMD_ACT: begin
                f_act  <= f_cnt_t'(1);
                f_open <= 1'b1;
                f_row  <= {sdram_ba, sdram_a};
                f_pend <= 1'b1;
            end
            CMD_READ: begin
                f_rd   <= f_cnt_t'(1);
                f_pend <= 1'b0;
            end
            CMD_WRITE: begin
                f_wr   <= f_cnt_t'(1);
                f_pend <= 1'b0;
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

        if (f_taken) f_req <= {req_write, req_addr, req_wdata};

        // Reset stands for a power cycle of the chip: the record starts afresh.
        if (rst) begin
            f_age       <= '0;
            f_act       <= f_cnt_t'(F_SAT);
            f_pre       <= f_cnt_t'(F_SAT);
            f_ref       <= f_cnt_t'(F_SAT);
            f_lmr       <= f_cnt_t'(F_SAT);
            f_wr        <= f_cnt_t'(F_SAT);
            f_rd        <= f_cnt_t'(F_SAT);
            f_open      <= 1'b0;
            f_pend      <= 1'b0;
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
                    assert (f_open);
                    assert (f_act >= f_cnt_t'(C_RCD));
                    assert (sdram_ba == f_row[14:13]);  // the bank whose row is open
                    assert (!sdram_a[10]);
                    // The data pins are free of read data before a WRITE drives them.
                    if (cmd == CMD_WRITE) assert (f_rd >= f_cnt_t'(C_TURN));
                end
                CMD_PRE: begin
                    assert (sdram_a[10]);
                    if (f_open) begin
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
            // since the last one. A row is opened after a refresh and closed
            // before the next, so it is never open for longer than that either.
            if (f_mode_set) assert (f_ref <= f_cnt_t'(C_REFI));
            if (f_open) assert (f_act < f_ref);

            // ---- each request taken is one access, and nothing else is ----------
            // In the clock after a request is taken it is on the pins: as its
            // READ or WRITE if its row is open, as the ACTIVATE of its row if not.
            if ($past(f_taken)) begin
                assert (cmd == CMD_ACT || f_rw);
                if (cmd == CMD_ACT) begin
                    assert ({sdram_ba, sdram_a} == $past(req_addr[23:9]));
                end else begin
                    assert ((cmd == CMD_WRITE) == $past(req_write));
                    assert (f_row == $past(req_addr[23:9]));
                    assert (sdram_a[8:0] == $past(req_addr[8:0]));
                    if (cmd == CMD_WRITE) assert (sdram_dq_out == $past(req_wdata));
                end
            end
            if (cmd == CMD_ACT) assert ($past(f_taken));

            // The request a row was opened for gets its READ or WRITE as soon
            // as the rules allow, and no other request is taken before that.
            if (f_pend) begin
                assert (f_open);
                assert (!$past(f_taken));
                assert (f_act <= f_cnt_t'(C_FIRST));
                assert (cmd != CMD_PRE);
            end
            if (f_rw && f_pend) begin
                assert ((cmd == CMD_WRITE) == f_req_write);
                assert (f_row == f_req_addr[23:9]);
                assert (sdram_a[8:0] == f_req_addr[8:0]);
                if (cmd == CMD_WRITE) assert (sdram_dq_out == f_req_wdata);
            end
            // Every READ or WRITE is one of these two kinds.
            if (f_rw) assert (f_pend || $past(f_taken));

            // A read is answered READ_DELAY clocks after READ was on the pins,
            // with what the data pins carried in the clock before the answer.
            assert (rsp_valid == f_rd_hist[READ_DELAY-1]);
            if (rsp_valid) assert (rsp_rdata == $past(sdram_dq_in));

            // ---- invariants: tie the controller's own state to the record -------
            assert (rc_cnt   <= RW'(C_RC - 1));
            assert (gap_cnt  <= GW'(at_least(C_RP, C_MRD) - 1));
            assert (ras_cnt  <= AW'(C_RAS - 1));
            assert (wr_cnt   <= DW'(C_WR - 1));
            assert (turn_cnt <= TW'(C_TURN - 1));
            assert (ref_cnt  <= FW'(C_REF_PERIOD));
            assert (refresh_due == (ref_cnt == FW'(C_REF_PERIOD)));
            assert (init_refs <= IW'(INIT_REFRESHES));
            if (state == S_INIT) assert (wait_cnt <= WW'(C_INIT - 1));
            if (pend) assert (state == S_OPEN && wait_cnt <= WW'(C_RCD - 1));
            assert (f_age <= f_cnt_t'(F_SAT) && f_act <= f_cnt_t'(F_SAT) && f_pre <= f_cnt_t'(F_SAT));
            assert (f_ref <= f_cnt_t'(F_SAT) && f_lmr <= f_cnt_t'(F_SAT) && f_wr <= f_cnt_t'(F_SAT));
            assert (f_rd <= f_cnt_t'(F_SAT));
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
            if (state == S_IDLE || state == S_OPEN) begin
                assert (f_init_refs == 2'd2);
                assert (f_mode_set || cmd == CMD_LMR);
            end

            // "A row is open", which row, and "its first access is still to
            // come" mean the same to the state machine and the record.
            assert ((state == S_OPEN) == (f_open ? (cmd != CMD_PRE) : (cmd == CMD_ACT)));
            if (state == S_OPEN) begin
                assert (sdram_ba == open_row[14:13]);
                // The row of the request taken last, which `req_same` is about.
                assert (f_have && f_before == open_row);
                assert (open_row == ((cmd == CMD_ACT) ? {sdram_ba, sdram_a} : f_row));
            end
            assert (pend == (f_pend ? !f_rw : (cmd == CMD_ACT)));
            if (pend && cmd != CMD_ACT) assert ({is_write, open_row, col, wdata} == f_req);
            if (f_ref_seen && cmd != CMD_REF && !refresh_due) assert (f_ref == f_cnt_t'(ref_cnt));
        end

        // A read is answered; a write and a routine refresh happen.
        cover (f_past_valid && rsp_valid);
        cover (f_past_valid && cmd == CMD_WRITE);
        cover (f_past_valid && f_mode_set && cmd == CMD_REF);
        // Words follow each other without a gap: two READs, two WRITEs, a READ
        // after a WRITE; and a WRITE after a READ as soon as the pins are free.
        cover (f_past_valid && cmd == CMD_READ && f_rd == f_cnt_t'(1));
        cover (f_past_valid && cmd == CMD_WRITE && f_wr == f_cnt_t'(1));
        cover (f_past_valid && cmd == CMD_READ && f_wr == f_cnt_t'(1));
        cover (f_past_valid && cmd == CMD_WRITE && f_rd == f_cnt_t'(C_TURN));
        // One row after another as closely as the rules allow, and a refresh
        // that closes a row which was in use.
        cover (f_past_valid && cmd == CMD_ACT && f_act == f_cnt_t'(C_CYCLE));
        cover (f_past_valid && f_mode_set && cmd == CMD_REF && f_act < f_ref && f_rd < f_act);
    end
`endif
endmodule
