// The texture cache: keeps copies of blocks of the memory in block RAM, so
// that the rasteriser can read four texture words at once in every clock,
// and fetches a block from the memory when a pixel needs one that is not
// there.
//
// It knows nothing of textures. A block is 2**BLOCK words of the memory from
// an address that is a multiple of that (64 words: one row of the SDRAM
// holds eight of them side by side, so a block is read in one go). Textures
// are kept in the memory in Morton order, in which a block is an 8 x 8
// square of texels, and the four texels around any point have four different
// lowest two address bits (sim/models/raster_model.py, "The texture").
//
// So the store is four memories, one for each value of an address's lowest
// two bits ("quarter" below), as in the texture store this replaces: a
// lookup asks each of the four for one word, and each of those may be in a
// different block.
//
// Which blocks are there. The cache keeps 2**SETS blocks, each in a place
// of its own. The lowest SETS - 1 bits of a place's number are the block's;
// the top bit comes with the lookup (`lk_top`), and the user chooses what
// it is (docs/two-textures.md):
//
//   the next bit of the block's number   the cache is one: a block can be in
//                                        one place only
//   which of two textures it is for      the cache is split in two halves,
//                                        and neither texture can push a
//                                        block of the other's out
//
// What is kept with each place is the rest of the number of the block that
// is in it (the "tag"), from bit SETS - 1 up, and whether there is one at
// all. A lookup reads that for each of its four words and compares. This is
// the simplest kind of cache ("direct mapped"): two blocks with the same
// place cannot be kept at the same time, and each pushes the other out.
//
// The user may change what the top bit is from one lookup to the next, with
// no flush. A place's lower bits and its tag are the whole number of the
// block in it, whatever the top bit was when it was fetched: so a hit is
// always the right block. A block may then be there twice, once in each
// half, which wastes a place and does no harm.
//
// A lookup takes three clocks, and one can start in every clock:
//
//   0   lk_valid, with for each quarter: whether a word of it is needed,
//       its block's number, the top bit of the block's place in the cache,
//       and the word's place in the block. The tags and the
//       words are read at the same time (rtl/rast/rast_texram.sv)
//   1   the tags are there
//   2   compared: are all the blocks that are needed in the cache?
//   3   lk_hit, with the four words; or lk_miss.
//
// A miss: lk_miss is high for one clock, and `busy` from that clock on. The
// lookup that missed, those started after it and the one offered in that
// very clock are dropped, without a word about them. The first block that
// was missing is fetched: 2**BLOCK reads, as fast as the memory takes them,
// the first of them asked for in the clock after lk_miss.
// When `busy` is low again that block is in the cache, and the user starts
// again with the lookup that missed. If that needs another block as well it
// misses again, at most four times. (Its own blocks never push each other
// out: neighbouring squares of a texture have numbers that differ in their
// lowest two bits, which a place always has: SETS must be at least 3.)
//
// No lookups while `busy`. So nothing is ever read while it is written, and
// a block that is half fetched is never seen.
//
// `flush`, one clock while not busy, empties the cache: every place is
// marked as having no block, one per clock (`busy` meanwhile). The same
// happens after reset. Whoever writes to a part of the memory that may be
// in the cache has to do this, or the old words stay.
module rast_cache #(
    parameter int unsigned AW    = 24,
    parameter int unsigned BLOCK = 6,     // a block is 2**BLOCK words; at least 3
    parameter int unsigned SETS  = 9,     // 2**SETS blocks are kept; at least 3

    localparam int unsigned BKW = AW - BLOCK,     // bits of a block's number
    localparam int unsigned WW  = BLOCK - 2       // bits of a word's place in its quarter of a block
) (
    input  logic                clk,
    input  logic                rst,        // synchronous, active high

    input  logic                flush,      // one clock, not while busy
    output logic                busy,
    output logic [31:0]         fetches,    // blocks fetched since the last flush
    output logic                fetched,    // one clock for each block that is fetched

    input  logic                lk_valid,   // not while busy
    input  logic [3:0]          lk_need,    // which quarters' words are needed
    input  logic [3:0][BKW-1:0] lk_block,   // for each quarter: the block's number,
    input  logic [3:0]          lk_top,     //   the top bit of its place in the cache,
    input  logic [3:0][WW-1:0]  lk_word,    //   and the word's place in the block (without its lowest two bits)
    output logic                lk_hit,     // three clocks later: all that was needed is there,
    output logic [3:0][15:0]    lk_data,    //   and these are the words
    output logic                lk_miss,    // or it is not: see above

    output logic                req_valid,  // memory reads
    input  logic                req_ready,
    output logic [AW-1:0]       req_addr,
    input  logic                rsp_valid,
    input  logic [15:0]         rsp_rdata
);
    localparam int unsigned TAGW = BKW - (SETS - 1);    // (a tag has the bit that `lk_top` may take the place of)
    localparam int unsigned DW   = SETS + WW;           // address bits of one of the four memories

    if (BLOCK < 3 || SETS < 3 || BKW <= SETS) begin : g_check
        $error("rast_cache: BLOCK must be at least 3, SETS at least 3, and the cache smaller than the memory");
    end

    // ---- what is written -------------------------------------------------------
    // Through registers: these come from one place and go to block RAMs all
    // over the chip.
    logic            tag_we;
    logic [SETS-1:0] tag_at;
    logic [TAGW:0]   tag_new;       // {there is a block, the rest of its number}
    logic            word_we;
    logic [1:0]      word_quarter;
    logic [DW-1:0]   word_at;
    logic [15:0]     word_new;

    // ---- lookups -----------------------------------------------------------------
    logic                v1, v2;
    logic [3:0]          need1, need2;
    logic [3:0][BKW-1:0] block1, block2;
    logic [3:0]          top1, top2;
    logic [TAGW:0]       tag_ram [4];       // from the tag memories, late in the clock
    logic [TAGW:0]       tag_q [4];         // and a clock later
    logic [3:0]          there;             // for each quarter: its block is in the cache

    for (genvar b = 0; b < 4; b++) begin : g_quarter
        wire [SETS-1:0] place = {lk_top[b], lk_block[b][SETS-2:0]};

        ram_dual_clock #(.WIDTH(TAGW + 1), .DEPTH(2**SETS)) u_tags (
            .wr_clk (clk),
            .wr_en  (tag_we),
            .wr_addr(tag_at),
            .wr_data(tag_new),
            .rd_clk (clk),
            .rd_addr(place),
            .rd_data(tag_ram[b])
        );

        rast_texram #(.WORDS(2**DW), .AW(DW)) u_words (
            .clk    (clk),
            .wr_en  (word_we && word_quarter == 2'(b)),
            .wr_addr(word_at),
            .wr_data(word_new),
            .rd_addr({place, lk_word[b]}),
            .rd_data(lk_data[b])
        );

        always_ff @(posedge clk) tag_q[b] <= tag_ram[b];

        assign there[b] = (tag_q[b] == {1'b1, block2[b][BKW-1:SETS-1]});
    end

    wire [3:0] missing  = need2 & ~there;
    wire       miss_now = v2 && (missing != '0);

    // The first quarter whose block is missing; and the place that this
    // lookup looks for it in, which is where it must be put: anywhere else,
    // the lookup would miss for ever.
    logic [BKW-1:0] wanted;
    logic           wanted_top;
    always_comb begin
        {wanted_top, wanted} = {top2[3], block2[3]};
        for (int b = 2; b >= 0; b--) if (missing[b]) {wanted_top, wanted} = {top2[b], block2[b]};
    end

    // The fetch starts from lk_miss, the miss a clock later, and from the
    // block wanted as it was then. Started from miss_now itself, the path
    // went from the tags through the comparison and the choice of a block
    // to everything a fetch sets, and was the slowest of some placements.
    logic [BKW-1:0] wanted_q;
    logic           wanted_top_q;

    always_ff @(posedge clk) begin
        wanted_q     <= wanted;
        wanted_top_q <= wanted_top;
        v1      <= lk_valid && !miss_now && !lk_miss && !rst;
        v2      <= v1 && !miss_now && !rst;
        lk_hit  <= v2 && !miss_now && !rst;
        lk_miss <= miss_now && !rst;
        need1   <= lk_need;
        need2   <= need1;
        block1  <= lk_block;
        block2  <= block1;
        top1    <= lk_top;
        top2    <= top1;
    end

    // ---- fetching and flushing -----------------------------------------------------
    typedef enum logic [2:0] {C_FLUSH, C_IDLE, C_FETCH, C_TAG, C_SETTLE} state_t;
    state_t state;

    logic [SETS-1:0]  flush_at;   // flushing: the place that is next
    logic [SETS-1:0]  fetch_at;    // the block being fetched: the place it is put in,
    logic [TAGW-1:0]  fetch_tag;   //   and its tag
    logic [BLOCK:0]   to_ask;      // reads still to ask for
    logic [BLOCK-1:0] word;        // the place in the block of the next answer

    logic             got;         // an answer, a clock ago (it comes late in the clock),
    logic [15:0]      got_data;    //   and what it was

    always_ff @(posedge clk) begin
        got      <= rsp_valid && !rst;
        got_data <= rsp_rdata;
    end

    assign busy = (state != C_IDLE) || lk_miss;

    // What the user promises (rtl/common/promise.sv; not in the hardware): no
    // lookup while busy, but for the one that is offered in the very clock
    // the miss is said, which is dropped; and `flush` only while not busy,
    // or it would be lost. Since words and tags are written only while busy
    // (and a clock longer: C_SETTLE), nothing is read while it is written.
    promise no_lookup_while_busy (.clk, .rst, .kept(!(lk_valid && busy && !lk_miss)));
    promise flush_while_not_busy (.clk, .rst, .kept(!(flush && busy)));

    always_ff @(posedge clk) begin
        tag_we  <= 1'b0;
        word_we <= 1'b0;
        fetched <= 1'b0;
        unique case (state)
            C_FLUSH: begin
                tag_we    <= 1'b1;
                tag_at    <= flush_at;
                tag_new   <= '0;
                flush_at <= flush_at + SETS'(1);
                if (flush_at == '1) state <= C_SETTLE;
            end
            C_IDLE: begin
                if (flush) begin
                    flush_at <= '0;
                    fetches   <= '0;
                    state     <= C_FLUSH;
                end else if (lk_miss) begin
                    fetch_at  <= {wanted_top_q, wanted_q[SETS-2:0]};
                    fetch_tag <= wanted_q[BKW-1:SETS-1];
                    req_valid <= 1'b1;
                    req_addr  <= {wanted_q, BLOCK'(0)};
                    to_ask    <= (BLOCK + 1)'(2**BLOCK);
                    word      <= '0;
                    fetches   <= fetches + 32'd1;
                    fetched   <= 1'b1;
                    state     <= C_FETCH;
                end
            end
            C_FETCH: begin
                if (req_valid && req_ready) begin
                    req_addr <= req_addr + AW'(1);
                    to_ask   <= to_ask - (BLOCK + 1)'(1);
                    if (to_ask == (BLOCK + 1)'(1)) req_valid <= 1'b0;
                end
                if (got) begin
                    word_we      <= 1'b1;
                    word_quarter <= word[1:0];
                    word_at      <= {fetch_at, word[BLOCK-1:2]};
                    word_new     <= got_data;
                    word         <= word + BLOCK'(1);
                    if (word == '1) state <= C_TAG;
                end
            end
            C_TAG: begin
                tag_we  <= 1'b1;
                tag_at  <= fetch_at;
                tag_new <= {1'b1, fetch_tag};
                state   <= C_SETTLE;
            end
            // The last tag is written in this clock. A lookup in it would
            // read the tag as it was, so `busy` lasts one clock more.
            C_SETTLE: state <= C_IDLE;
            default: state <= C_FLUSH;
        endcase

        if (rst) begin
            state     <= C_FLUSH;
            flush_at <= '0;
            fetches   <= '0;
            fetched   <= 1'b0;
            req_valid <= 1'b0;
        end
    end
endmodule
