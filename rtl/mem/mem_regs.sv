// Memory access from the register bus: lets the PC read and write SDRAM words
// one at a time. Meant for bring-up and tests, not for speed.
//
//   +0x00 MEM_ADDR    read/write  [23:0] word address of the next access
//   +0x04 MEM_DATA    read/write  [15:0] reading or writing this register reads or
//                                 writes the SDRAM word at MEM_ADDR, then adds 1 to MEM_ADDR
//   +0x08 MEM_STATUS  read only   [0] SDRAM start-up sequence finished
//
// Keep this table in step with sw/host/hostlink.py.
//
// This is the first bus target that makes the bridge wait: bus_ready stays low
// until the SDRAM controller has taken a write, or has answered a read, and
// then comes one clock later, from a register. That clock is the price of
// keeping the memory side's "ready" out of the bus's timing path: the bridge
// decides what to do next from bus_ready within the same clock.
module mem_regs (
    input  logic        clk,
    input  logic        rst,          // synchronous, active high

    input  logic        bus_valid,    // already qualified with this target's address range
    input  logic        bus_write,
    input  logic [7:0]  bus_addr,     // offset within the range
    input  logic [31:0] bus_wdata,
    output logic        bus_ready,
    output logic [31:0] bus_rdata,

    // To rtl/mem/sdram_ctrl.sv
    output logic        req_valid,
    input  logic        req_ready,
    output logic        req_write,
    output logic [23:0] req_addr,
    output logic [15:0] req_wdata,
    input  logic        rsp_valid,
    input  logic [15:0] rsp_rdata,
    input  logic        init_done
);
    localparam logic [7:0] A_ADDR   = 8'h00;
    localparam logic [7:0] A_DATA   = 8'h04;
    localparam logic [7:0] A_STATUS = 8'h08;

    logic [23:0] addr;
    logic        sent;     // request taken by the controller
    logic        done;     // write taken or read answered: the bus access ends in this clock
    logic [15:0] rdata_q;  // the word read

    wire data_access = bus_valid && (bus_addr == A_DATA);

    assign req_valid = data_access && !sent;
    assign req_write = bus_write;
    assign req_addr  = addr;
    assign req_wdata = bus_wdata[15:0];

    always_comb begin
        unique case (bus_addr)
            A_ADDR: begin
                bus_ready = 1'b1;
                bus_rdata = {8'd0, addr};
            end
            A_DATA: begin
                bus_ready = done;
                bus_rdata = {16'd0, rdata_q};
            end
            A_STATUS: begin
                bus_ready = 1'b1;
                bus_rdata = {31'd0, init_done};
            end
            default: begin
                bus_ready = 1'b1;
                bus_rdata = '0;
            end
        endcase
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            addr <= '0;
            sent <= 1'b0;
            done <= 1'b0;
        end else begin
            if (bus_valid && bus_write && bus_addr == A_ADDR) addr <= bus_wdata[23:0];

            if (data_access) begin
                if (req_ready) sent <= 1'b1;
                // A write is finished when the controller takes it; a read
                // when the data is back.
                if (bus_write ? req_ready : rsp_valid) done <= 1'b1;
                if (rsp_valid) rdata_q <= rsp_rdata;
                if (done) begin
                    done <= 1'b0;
                    sent <= 1'b0;
                    addr <= addr + 24'd1;
                end
            end
        end
    end

    wire _unused = &{1'b0, bus_wdata[31:24]};
endmodule
