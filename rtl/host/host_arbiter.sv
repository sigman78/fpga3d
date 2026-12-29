// Two host ports on one register bus: the serial line's bridge and the
// FT232H link's (rtl/host/host_uart.sv, host_ft245.sv).
//
// The bus has one owner at a time. It changes hands only between two
// accesses: when the owner asks for nothing, or in the clock its access is
// answered. So an access is never cut short, and if both ports have requests
// all the time they take turns: one that waits is passed at most once.
// The bus stays with the last owner, so a port that works alone never waits.
//
// What this does not do: a block command is many accesses, and the other
// port's may come in between two of them. Two programs that both use the
// memory address register, or the rasteriser, disturb each other as they
// would on one port. One program at a time draws; the other port is for
// looking (registers that have no effect when read).
//
// A port holds its request unchanged until `ready`, which is high for one
// clock. The bus answers only what it is asked. The read data need not come
// through here: they belong to the port that gets `ready`.
module host_arbiter (
    input  logic              clk,
    input  logic              rst,      // synchronous, active high

    input  logic [1:0]        valid,    // from the ports
    input  logic [1:0]        write,
    input  logic [1:0][15:0]  addr,
    input  logic [1:0][31:0]  wdata,
    output logic [1:0]        ready,

    output logic              bus_valid,
    output logic              bus_write,
    output logic [15:0]       bus_addr,
    output logic [31:0]       bus_wdata,
    input  logic              bus_ready
);
    logic owner;

    assign bus_valid = valid[owner];
    assign bus_write = write[owner];
    assign bus_addr  = addr[owner];
    assign bus_wdata = wdata[owner];
    assign ready     = {bus_ready && owner, bus_ready && !owner};

    always_ff @(posedge clk) begin
        if (rst) owner <= 1'b0;
        else if (valid[!owner] && (!valid[owner] || bus_ready)) owner <= !owner;
    end

`ifdef FORMAL
    /* verilator lint_off PROCASSINIT */
    logic f_past_valid = 1'b0;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge clk) f_past_valid <= 1'b1;

    // How many accesses of the other port were answered while this one waited.
    logic [1:0][1:0] f_passed;
    always_ff @(posedge clk) begin
        for (int i = 0; i < 2; i++) begin
            if (rst || !valid[i] || ready[i]) f_passed[i] <= '0;
            else if (ready[1 - i])            f_passed[i] <= f_passed[i] + 2'd1;
        end
    end

    always_ff @(posedge clk) begin
        if (!f_past_valid) assume (rst);
        if (rst) assume (valid == '0);
        assume (!(bus_ready && !bus_valid));

        if (f_past_valid && !$past(rst)) begin
            for (int i = 0; i < 2; i++) begin
                // The ports hold their requests.
                if ($past(valid[i]) && !$past(ready[i])) begin
                    assume (valid[i]);
                    assume ({write[i], addr[i], wdata[i]} == $past({write[i], addr[i], wdata[i]}));
                end
                // An answer goes to a port that asked, and with its own request on the bus.
                if (ready[i]) begin
                    assert (valid[i]);
                    assert ({bus_write, bus_addr, bus_wdata} == {write[i], addr[i], wdata[i]});
                end
                // One that waits is passed at most once, and then has the bus.
                assert (f_passed[i] <= 2'd1);
                if (valid[i] && f_passed[i] == 2'd1) assert (owner == 1'(i));
            end
            assert (ready != 2'b11);
            assert (|ready == bus_ready);

            // The bus sees a request to its end, unchanged, whatever the other port does.
            if ($past(bus_valid) && !$past(bus_ready)) begin
                assert (bus_valid);
                assert ({bus_write, bus_addr, bus_wdata} == $past({bus_write, bus_addr, bus_wdata}));
                assert (owner == $past(owner));
            end
            // Nobody waits while the bus is idle: at most the clock it takes to change hands.
            if ($past(valid) != '0 && !$past(bus_valid)) assert (bus_valid);
        end

        // Both ask at once and both are served; the bus changes hands twice.
        cover (f_past_valid && !$past(rst) && $past(ready) == 2'b01 && ready == 2'b10);
        cover (f_past_valid && !$past(rst) && $past(ready) == 2'b10 && ready == 2'b01);
    end
`endif
endmodule
