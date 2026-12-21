// Framebuffer line fetch, on the system clock: reads one line of pixels from
// the SDRAM into the line buffer when the display asks for it.
//
// The framebuffer is WIDTH x HEIGHT pixels of 16 bits, one memory word each,
// line after line from the word address `base`. `base` is taken when line 0
// is fetched, so changing it switches pictures between two frames, never in
// the middle of one.
//
// The line buffer holds two lines: line n goes into half n[0], while the
// display reads the other half (see fb_display.sv). The display side says
// which line it wants as an offset in pixels from the top left.
//
// A request to start while the previous line is still being read is dropped,
// and `overrun` pulses: the memory was too busy to deliver the line in time,
// and the display will show an old line in its place.
module fb_fetch #(
    parameter int unsigned WIDTH  = 320,
    parameter int unsigned HEIGHT = 240,
    parameter int unsigned AW     = 24,

    localparam int unsigned CW = $clog2(WIDTH),
    localparam int unsigned OW = $clog2(WIDTH * HEIGHT)
) (
    input  logic          clk,
    input  logic          rst,        // synchronous, active high

    input  logic          enable,     // 0: requests to start are ignored
    input  logic [AW-1:0] base,
    input  logic          start,      // one clock: fetch the line described by the next three
    input  logic          first,      // it is line 0
    input  logic          half_in,    // half of the line buffer it goes into
    input  logic [OW-1:0] offset,     // pixels from the top left of the framebuffer to its start
    output logic          overrun,    // one clock: a start was dropped

    // Memory, reads only (to a port of mem_arbiter)
    output logic          req_valid,
    input  logic          req_ready,
    output logic [AW-1:0] req_addr,
    input  logic          rsp_valid,
    input  logic [15:0]   rsp_rdata,

    // Line buffer write port
    output logic          buf_we,
    output logic [CW:0]   buf_addr,   // {half, column}
    output logic [15:0]   buf_data
);
    logic          busy;
    logic          half;
    logic [AW-1:0] frame_base;  // base of the frame being shown
    logic [CW:0]   to_ask;      // reads still to request (counts down from WIDTH)
    logic [CW-1:0] column;      // column of the next answer
    logic [CW:0]   to_get;      // answers still to come

    wire [AW-1:0] line_addr = (first ? base : frame_base) + AW'(offset);

    // req_valid is `busy && to_ask != 0`, kept in a flip-flop of its own: set
    // at the start of a line, cleared when the last read is taken. The
    // arbiter's choice among all users of the memory starts from here, so it
    // should not start behind a comparison. (In simulation the two are
    // compared in every clock: below.)
    //
    // An answer waits one clock in flip-flops here before it is used. Whose
    // answer it is the arbiter says late in the clock (it looks that up),
    // and the arbiter is not near: with the line buffer's write and this
    // unit's counters behind it, that was the design's slowest path. A line
    // is ready one clock later for it, of the thousands there are.
    logic        answer;
    logic [15:0] answer_data;

    always_ff @(posedge clk) begin
        answer      <= rsp_valid && !rst;
        answer_data <= rsp_rdata;
    end

    assign buf_we    = busy && answer;
    assign buf_addr  = {half, column};
    assign buf_data  = answer_data;

    always_ff @(posedge clk) begin
        if (rst) begin
            busy      <= 1'b0;
            req_valid <= 1'b0;
            overrun   <= 1'b0;
        end else begin
            overrun <= start && enable && busy;

            if (req_valid && req_ready) begin
                req_addr <= req_addr + 1'b1;
                to_ask   <= to_ask - 1'b1;
                if (to_ask == (CW + 1)'(1)) req_valid <= 1'b0;
            end
            if (buf_we) begin
                column <= column + 1'b1;
                to_get <= to_get - 1'b1;
                if (to_get == (CW + 1)'(1)) busy <= 1'b0;
            end

            if (start && enable && !busy) begin
                busy      <= 1'b1;
                req_valid <= 1'b1;
                half     <= half_in;
                req_addr <= line_addr;
                to_ask   <= (CW + 1)'(WIDTH);
                to_get   <= (CW + 1)'(WIDTH);
                column   <= '0;
                if (first) frame_base <= base;
            end
        end
    end

`ifndef SYNTHESIS
    always_ff @(posedge clk)
        if (!rst) assert (req_valid == (busy && to_ask != '0)) else $error("req_valid is not what it stands for: busy with reads still to ask for");
`endif
endmodule
