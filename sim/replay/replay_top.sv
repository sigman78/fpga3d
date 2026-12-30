// The rasteriser with the board's way in: bytes, the host bridge, and the core's registers between the bridge's bus and
// the rasteriser's (as in rtl/vgafpga_core.sv; nothing else is on the bus). For sim/replay/replay.cpp.
module replay_top (
    input  logic        clk,
    input  logic        rst,

    input  logic [7:0]  in_data,      // commands, as the PC sends them
    input  logic        in_valid,
    output logic        in_ready,
    output logic [7:0]  out_data,     // the answers to reads
    output logic        out_valid,

    output logic        busy,         // the rasteriser is
    output logic        idle,         // no write is on its way to it

    output logic        req_valid,
    input  logic        req_ready,
    output logic        req_write,
    output logic [23:0] req_addr,
    output logic [15:0] req_wdata,
    input  logic        rsp_valid,
    input  logic [15:0] rsp_rdata
);
    logic        host_valid, host_write, host_ready;
    logic [15:0] host_addr;
    logic [31:0] host_wdata, host_rdata;

    host_bridge u_bridge (
        .clk, .rst,
        .in_data, .in_valid, .in_ready,
        .out_data, .out_valid, .out_ready(1'b1),
        .bus_valid(host_valid), .bus_write(host_write), .bus_addr(host_addr), .bus_wdata(host_wdata),
        .bus_ready(host_ready), .bus_rdata(host_rdata)
    );

    logic        bus_valid, bus_write, bus_taken, bus_done, sel_rast, rast_ready;
    logic [7:0]  bus_addr;
    logic [31:0] bus_wdata, rast_rdata;
    logic [1:0]  rast_kind, rast_kind_next;

    rast_write_kind u_rast_kind (.addr(host_addr[7:0]), .kind(rast_kind_next));

    assign bus_taken  = bus_valid && (rast_ready || !sel_rast);
    assign host_ready = bus_done;
    assign idle       = !host_valid && !bus_valid;

    always_ff @(posedge clk) begin
        bus_valid  <= !rst && host_valid && !bus_done && !bus_taken;
        bus_write  <= host_write;
        bus_addr   <= host_addr[7:0];
        bus_wdata  <= host_wdata;
        rast_kind  <= rast_kind_next;
        sel_rast   <= host_addr[15:8] == 8'h05;
        bus_done   <= !rst && bus_taken;
        host_rdata <= rast_rdata;
    end

    rasteriser #(.DEPTH_WORDS(76_800)) u_rasteriser (
        .clk, .rst,
        .bus_valid(bus_valid && sel_rast), .bus_write, .bus_addr, .bus_kind(rast_kind), .bus_wdata,
        .bus_ready(rast_ready), .bus_rdata(rast_rdata),
        .busy,
        .req_valid, .req_ready, .req_write, .req_addr, .req_wdata, .rsp_valid, .rsp_rdata
    );
endmodule
