// Copies a texture from the memory into the texture store.
//
// `load` starts it: 4**n words are read from address `base` on, as fast as
// the memory takes the requests, and each answer is written to the store,
// row after row: the first 2**n words are row v = 0, u = 0 to 2**n - 1.
// Answers come back in the order of the requests, so two counters do: one
// for what is still to be asked, one for where the next answer goes.
// `loading` is high from the clock after `load` until the last word has been
// handed to the store.
module rast_texload #(
    parameter int unsigned AW = 24,
    parameter int unsigned TB = 8      // the largest texture is 2**TB texels a side
) (
    input  logic          clk,
    input  logic          rst,        // synchronous, active high

    input  logic          load,       // one clock; not while loading
    input  logic [3:0]    n,          // the texture is 2**n texels a side; at most TB
    input  logic [AW-1:0] base,
    output logic          loading,

    output logic          req_valid,  // memory reads
    input  logic          req_ready,
    output logic [AW-1:0] req_addr,
    input  logic          rsp_valid,
    input  logic [15:0]   rsp_rdata,

    output logic          wr_en,      // to the texture store
    output logic [TB-1:0] wr_u,
    output logic [TB-1:0] wr_v,
    output logic [15:0]   wr_data
);
    localparam int unsigned CW = 2 * TB + 1;

    logic [CW-1:0] to_ask;    // words still to ask for
    logic [CW-1:0] to_get;    // answers still to come
    logic [TB-1:0] u, v;      // where the next answer goes
    logic [TB-1:0] last;      // the last u of a row

    always_ff @(posedge clk) begin
        wr_en <= 1'b0;
        if (rst) begin
            loading   <= 1'b0;
            req_valid <= 1'b0;
        end else if (load) begin
            loading   <= 1'b1;
            req_valid <= 1'b1;
            req_addr  <= base;
            to_ask    <= CW'(1) << {n, 1'b0};
            to_get    <= CW'(1) << {n, 1'b0};
            last      <= TB'((CW'(1) << n) - CW'(1));
            u         <= '0;
            v         <= '0;
        end else if (loading) begin
            if (req_valid && req_ready) begin
                req_addr <= req_addr + AW'(1);
                to_ask   <= to_ask - CW'(1);
                if (to_ask == CW'(1)) req_valid <= 1'b0;
            end
            if (rsp_valid) begin
                wr_en   <= 1'b1;
                wr_u    <= u;
                wr_v    <= v;
                wr_data <= rsp_rdata;
                u       <= (u == last) ? '0 : u + TB'(1);
                if (u == last) v <= v + TB'(1);
                to_get  <= to_get - CW'(1);
                if (to_get == CW'(1)) loading <= 1'b0;
            end
        end
    end
endmodule
