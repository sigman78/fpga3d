// Framebuffer display, on the pixel clock: shows the low-resolution picture in
// the line buffer with every pixel doubled in both directions, and tells the
// system-clock side which line to fetch next.
//
// Line n of the framebuffer covers display lines 2n and 2n+1. The line buffer
// has two halves; line n is read from half n[0]. While it is on screen, line
// n+1 is fetched into the other half, so it has two display lines of time
// (64 us at 640x480) to arrive. Line 0 is asked for two display lines before
// the top of the picture.
//
// With each request goes the line's place in the framebuffer, as a number of
// pixels from the top left: this side has a slow clock and simply adds the
// width for every line, which saves the fast side a multiplication.
//
// Pixels are 16 bits, RGB565: red in [15:11], green in [10:5], blue in [4:0].
// Each colour is widened to 8 bits by repeating its top bits below, so that
// full scale stays full scale.
//
// The line buffer answers one clock after its address, so everything that
// travels with the pixel (data enable, sync, the alternative picture) is
// delayed by one clock here to stay aligned.
module fb_display #(
    parameter int unsigned H_ACTIVE = 640,
    parameter int unsigned V_ACTIVE = 480,
    parameter int unsigned V_TOTAL  = 525,
    parameter int unsigned XW       = 10,
    parameter int unsigned YW       = 10,

    localparam int unsigned WIDTH = H_ACTIVE / 2,
    localparam int unsigned CW    = $clog2(WIDTH),                      // framebuffer column
    localparam int unsigned OW    = $clog2(WIDTH * (V_ACTIVE / 2))     // pixel offset in the framebuffer
) (
    input  logic          clk,        // pixel clock
    input  logic          rst,        // synchronous, active high

    input  logic          show,       // 1: show the framebuffer, 0: the alternative picture

    // From video_timing
    input  logic [XW-1:0] x,
    input  logic [YW-1:0] y,
    input  logic          de,
    input  logic          hsync,
    input  logic          vsync,
    // The alternative picture (the test pattern), valid with x and y
    input  logic [7:0]    alt_r,
    input  logic [7:0]    alt_g,
    input  logic [7:0]    alt_b,

    // To the system-clock side, through cdc_event
    output logic          fetch_send,   // one clock: fetch the line described by the next three
    output logic          fetch_first,  // it is line 0
    output logic          fetch_half,   // half of the line buffer it goes into
    output logic [OW-1:0] fetch_offset, // pixels from the top left of the framebuffer to its start

    // Line buffer read port
    output logic [CW:0]   buf_addr,   // {half, column}
    input  logic [15:0]   buf_data,   // one clock after buf_addr

    // The picture, one clock later than x, y, de
    output logic [7:0]    r,
    output logic [7:0]    g,
    output logic [7:0]    b,
    output logic          de_out,
    output logic          hsync_out,
    output logic          vsync_out
);
    if (H_ACTIVE % 2 != 0 || V_ACTIVE % 2 != 0 || V_TOTAL < V_ACTIVE + 2) begin : g_check
        $error("fb_display: the picture must have even sides and at least 2 blank lines");
    end

    // ---- which line to fetch --------------------------------------------------
    // At the start of an even display line 2n: fetch line n+1, if there is one.
    // At the start of the display line two before the top: fetch line 0.
    always_ff @(posedge clk) begin
        if (rst) begin
            fetch_send <= 1'b0;
        end else begin
            fetch_send <= 1'b0;
            if (x == '0) begin
                if (y == YW'(V_TOTAL - 2)) begin
                    fetch_send   <= 1'b1;
                    fetch_first  <= 1'b1;
                    fetch_half   <= 1'b0;
                    fetch_offset <= '0;
                end else if (y < YW'(V_ACTIVE - 2) && !y[0]) begin
                    fetch_send   <= 1'b1;
                    fetch_first  <= 1'b0;
                    fetch_half   <= !y[1];   // line y/2 + 1 is odd when y/2 is even
                    fetch_offset <= fetch_offset + OW'(WIDTH);
                end
            end
        end
    end

    // ---- pixel-doubled read ----------------------------------------------------
    // Framebuffer line y/2, column x/2: half y[1], column x/2.
    assign buf_addr = {y[1], CW'(x >> 1)};

    logic       show_q;
    logic [7:0] alt_r_q, alt_g_q, alt_b_q;

    always_ff @(posedge clk) begin
        show_q    <= show;
        alt_r_q   <= alt_r;
        alt_g_q   <= alt_g;
        alt_b_q   <= alt_b;
        de_out    <= de;
        hsync_out <= hsync;
        vsync_out <= vsync;
    end

    always_comb begin
        if (!de_out) begin
            {r, g, b} = '0;
        end else if (show_q) begin
            r = {buf_data[15:11], buf_data[15:13]};
            g = {buf_data[10:5],  buf_data[10:9]};
            b = {buf_data[4:0],   buf_data[4:2]};
        end else begin
            r = alt_r_q;
            g = alt_g_q;
            b = alt_b_q;
        end
    end
endmodule
