// Copies a texture from the memory into the texture store.
//
// `load` starts it: 4**n words are read from address `base` on, as fast as
// the memory takes the requests, and each answer is written to the store,
// row after row: the first 2**n words are row v = 0, u = 0 to 2**n - 1.
// With `levels` the reading goes on: the texture's smaller copies follow it
// in the memory, 4**(n-1) words for the one of half the size, and so on
// down to the single texel. Each goes to the store's picture of its size
// (wr_k: the one of 2**wr_k texels a side).
//
// Answers come back in the order of the requests, so two counters do: one
// for what is still to be asked, one for what is still to come; where the
// next answer goes is counted along. `loading` is high from the clock after
// `load` until the last word has been handed to the store.
//
// An answer goes into a register first, and is dealt with a clock later:
// "there is an answer" comes late in the clock (from the memory's side),
// and what depends on it here is several counters.
module rast_texload #(
    parameter int unsigned AW = 24,
    parameter int unsigned TB = 8      // the largest texture is 2**TB texels a side
) (
    input  logic          clk,
    input  logic          rst,        // synchronous, active high

    input  logic          load,       // one clock; not while loading
    input  logic [3:0]    n,          // the texture is 2**n texels a side; at most TB
    input  logic          levels,     // its smaller copies too
    input  logic [AW-1:0] base,
    output logic          loading,

    output logic          req_valid,  // memory reads
    input  logic          req_ready,
    output logic [AW-1:0] req_addr,
    input  logic          rsp_valid,
    input  logic [15:0]   rsp_rdata,

    output logic          wr_en,      // to the texture store
    output logic [3:0]    wr_k,
    output logic [TB-1:0] wr_u,
    output logic [TB-1:0] wr_v,
    output logic [15:0]   wr_data
);
    localparam int unsigned CW = 2 * TB + 1;

    logic [CW-1:0] to_ask;    // words still to ask for
    logic [CW-1:0] to_get;    // answers still to come
    logic [3:0]    k;         // the picture the next answer goes to,
    logic [TB-1:0] u, v;      //   and where in it
    logic [TB-1:0] last;      // the last u of a row, and the last v: 2**k - 1

    logic          got;       // an answer, a clock ago,
    logic [15:0]   got_data;  //   and what it was

    always_ff @(posedge clk) begin
        got      <= rsp_valid && !rst;
        got_data <= rsp_rdata;
    end

    // How many words in all: 4**n, or with the smaller copies
    // 4**n + 4**(n-1) + ... + 1, which is a 1 in every other bit up to bit 2n.
    logic [CW-1:0] words;

    always_comb begin
        words = '0;
        for (int j = 0; j <= TB; j++) words[2*j] = levels ? (4'(j) <= n) : (4'(j) == n);
    end

    always_ff @(posedge clk) begin
        wr_en <= 1'b0;
        if (rst) begin
            loading   <= 1'b0;
            req_valid <= 1'b0;
        end else if (load) begin
            loading   <= 1'b1;
            req_valid <= 1'b1;
            req_addr  <= base;
            to_ask    <= words;
            to_get    <= words;
            k         <= n;
            last      <= TB'((CW'(1) << n) - CW'(1));
            u         <= '0;
            v         <= '0;
        end else if (loading) begin
            if (req_valid && req_ready) begin
                req_addr <= req_addr + AW'(1);
                to_ask   <= to_ask - CW'(1);
                if (to_ask == CW'(1)) req_valid <= 1'b0;
            end
            if (got) begin
                wr_en   <= 1'b1;
                wr_k    <= k;
                wr_u    <= u;
                wr_v    <= v;
                wr_data <= got_data;
                if (u != last) begin
                    u <= u + TB'(1);
                end else begin
                    u <= '0;
                    if (v != last) begin
                        v <= v + TB'(1);
                    end else begin         // the picture is complete: on to the one of half the size
                        v    <= '0;
                        k    <= k - 4'd1;
                        last <= last >> 1;
                    end
                end
                to_get  <= to_get - CW'(1);
                if (to_get == CW'(1)) loading <= 1'b0;
            end
        end
    end
endmodule
