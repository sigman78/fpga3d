// Memory written on one clock and read on another: the usual way to hand a
// block of data between clock domains. Maps to an ECP5 block RAM.
//
// The two sides must not use the same address at the same time (the read
// would return a mix of old and new bits); it is up to the user to keep the
// writer and the reader in different parts of the memory.
//
// Read data appears one rd_clk after the address.
module ram_dual_clock #(
    parameter int unsigned WIDTH = 16,
    parameter int unsigned DEPTH = 1024,

    localparam int unsigned AW = $clog2(DEPTH)
) (
    input  logic             wr_clk,
    input  logic             wr_en,
    input  logic [AW-1:0]    wr_addr,
    input  logic [WIDTH-1:0] wr_data,

    input  logic             rd_clk,
    input  logic [AW-1:0]    rd_addr,
    output logic [WIDTH-1:0] rd_data
);
    logic [WIDTH-1:0] mem [DEPTH];

    always_ff @(posedge wr_clk) begin
        if (wr_en) mem[wr_addr] <= wr_data;
    end

    always_ff @(posedge rd_clk) begin
        rd_data <= mem[rd_addr];
    end
endmodule
