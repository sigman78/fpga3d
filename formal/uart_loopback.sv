// Formal testbench: uart_tx wired straight into uart_rx. The solver is free to
// choose every byte value and when to offer it; the properties say that what
// goes in comes out, once, unchanged and on time. Only used by uart_loopback.sby.
module uart_loopback (
    input logic       clk,
    input logic       rst,
    input logic [7:0] data,
    input logic       valid
);
    // Eight clocks per bit keeps a frame short (80 clocks) while leaving room
    // for the receiver's two-flop synchroniser inside half a bit.
    localparam int unsigned DIV = 8;

    logic       ready, line, rx_valid;
    logic [7:0] rx_data;

    uart_tx #(.CLK_HZ(DIV), .BAUD(1)) u_tx (
        .clk(clk), .rst(rst), .data(data), .valid(valid), .ready(ready), .txd(line)
    );
    uart_rx #(.CLK_HZ(DIV), .BAUD(1)) u_rx (
        .clk(clk), .rst(rst), .rxd(line), .data(rx_data), .valid(rx_valid)
    );

    logic f_past_valid = 1'b0;
    always_ff @(posedge clk) f_past_valid <= 1'b1;

    // Bookkeeping: the byte in flight, how long it has been in flight, and how
    // many have arrived.
    logic       f_pending;
    logic [7:0] f_sent;
    logic [7:0] f_age;
    logic [1:0] f_arrived;

    always_ff @(posedge clk) begin
        if (rst) begin
            f_pending <= 1'b0;
            f_age     <= '0;
            f_arrived <= '0;
        end else begin
            if (valid && ready) begin
                f_pending <= 1'b1;
                f_sent    <= data;
                f_age     <= '0;
            end else if (rx_valid) begin
                f_pending <= 1'b0;
            end else if (f_pending) begin
                f_age <= f_age + 8'd1;
            end
            if (rx_valid && f_arrived != 2'd3) f_arrived <= f_arrived + 2'd1;
        end
    end

    always_ff @(posedge clk) begin
        if (!f_past_valid) assume (rst);

        if (f_past_valid && !rst) begin
            // Nothing arrives that was not sent, and it arrives unchanged.
            if (rx_valid) begin
                assert (f_pending);
                assert (rx_data == f_sent);
            end
            // The previous byte has arrived by the time the next one is taken.
            // At this short bit time the two can fall in the same clock.
            if (valid && ready) assert (!f_pending || rx_valid);
            // A byte arrives within one frame time of being taken.
            assert (f_age < 8'(10 * DIV));
        end

        // A second byte with a chosen value arrives after a different first one.
        cover (f_past_valid && !rst && rx_valid && f_arrived == 2'd1 && rx_data == 8'hA5);
    end
endmodule
