// The last part of a pixel's way: from the engine's FIFO to the memory.
//
// A pixel arrives with its memory address, its colour (8 bits a part), its
// alpha and the dithering pattern's number for its place. Here the colour is dithered
// (put on the memory's scale and the pattern's number added, see
// rtl/rast/rast_engine.sv's stages and the model's to565), cut to the
// memory's 16 bits, and the pixel is written.
//
// With alpha blending, the pixel is first mixed with what the memory has at its
// address, so that word has to be read:
//
//   in --+--> read request ------------------> memory
//        |                                       |
//        +--> waiting (a FIFO) --+               | the word there
//                                v               v
//                               mix: 6 stages (widen it; multiply; add;
//                                |             dither; cut)
//                                |
//                                v
//                             finished (a FIFO) ---> write request --> memory
//
// The pixel waits in a FIFO while its read is on the way; answers come in
// the order of the reads, so the oldest waiting pixel is the one an answer
// belongs to. Without blending the pixel goes into the mix directly (which
// then leaves its colour as it is) and nothing is read.
//
// Reads and writes take turns in runs, not one by one: the memory does a
// run of reads next to each other, or of writes, at one a clock, and loses
// clocks whenever it changes from one to the other. So with blending this
// unit only reads for as long as pixels keep coming (and there is room), and
// when all the answers are in and no pixel is at the door, it writes all it
// has finished; then it reads again.
//
// The mixing (sim/models/raster_model.py, "Blending"), for each part:
//
//   weight = alpha + alpha[7]                          0 .. 256; the pixel's own alpha
//   0 over:           there + ((part - there) * weight >> 8)
//   1 additive:       there + (part * weight >> 8), stopping at 255
//   2 multiplying:    there * (part + part[7]) >> 8
//   3 premultiplied:  part + there + (-there * weight >> 8), stopping at 255
//
// All four are one sum and one product for each part, base + (term * weight
// >> 8): the blend mode chooses the three (stage 1), and the multiplier and
// the adder after it do not know which mode it is.
//
//                    base            term            weight
//   0 over           there           part - there    the alpha
//   1 additive       there           part            the alpha
//   2 multiplying    0               there           the pixel's own part
//   3 premultiplied  there + part    -there          the alpha
//
// Room. The mix cannot wait, so a pixel is let in only while this unit holds
// fewer than LIMIT pixels in all: that is less than either FIFO holds, so
// neither can be full.
//
// What the surroundings must see to (rtl/rast/rasteriser.sv): `rsp_valid`
// is for this unit's reads only. While `reading`, nobody else may read from
// the memory, since answers carry no name. An answer may come as early as
// the clock after its read was taken: it is kept for a clock here before it
// meets its pixel, and the waiting FIFO shows a pixel two clocks after it
// went in. (That clock is also there so that the memory's answer, which
// comes late in its clock, has only a register to reach.)
// `blend`, `blend_mode` and `dither` must not change while `busy`.
module rast_blend #(
    parameter int unsigned AW    = 24,
    parameter int unsigned DEPTH = 64       // of each FIFO: a power of two, at least 16
) (
    input  logic          clk,
    input  logic          rst,        // synchronous, active high

    input  logic          blend,      // mix with what is there
    input  logic [1:0]    blend_mode, //   0 the pixel over it, 1 added to it, 2 times it, 3 over it, premultiplied
    input  logic          dither,     // dithering is on

    input  logic          in_valid,   // a pixel from the engine
    output logic          in_ready,
    input  logic [AW-1:0] in_addr,
    input  logic [23:0]   in_color,   // red, green, blue
    input  logic [7:0]    in_alpha,   // with blending: how much of that colour, 255 all of it
    input  logic [2:0]    in_dither,  // the pattern's number, 0 if dithering is off

    output logic          req_valid,  // to the memory
    input  logic          read_ready,  //   taken if it is a read,
    input  logic          write_ready, //   and if it is a write. (Two, because what a read waits for is a long
                                       //   way, and has nothing to do with the FIFO that the writes come from.)
    output logic          req_write,
    output logic [AW-1:0] req_addr,
    output logic [15:0]   req_wdata,
    input  logic          rsp_valid,  // an answer to a read of this unit
    input  logic [15:0]   rsp_rdata,

    output logic          reading,    // reads are on the way whose answers have not come
    output logic          busy        // pixels are inside
);
    localparam int unsigned CW    = $clog2(DEPTH) + 1;
    localparam int unsigned LIMIT = DEPTH - 8;

    // A 16-bit colour with 8 bits per part: the upper bits repeated below.
    function automatic logic [23:0] wide(input logic [15:0] c);
        return {c[15:11], c[15:13], c[10:5], c[10:9], c[4:0], c[4:2]};
    endfunction

    // An 8-bit part made ready for dithering: on the scale of the memory's
    // colours, which are 8 apart (`less` is the part's upper 3 bits, a 32nd
    // of it) or, for green, 4 apart (its upper 2 bits, a 64th), plus the
    // little that the pattern has for this pixel. A colour that the memory
    // has is 8 (or 4) times its number plus its upper bits again (see
    // `wide`): taking those off leaves it with nothing below to be carried
    // up by the pattern, so it stays one colour. At most 255 - 7 + 7: no
    // carry out.
    function automatic logic [7:0] plus(input logic [7:0] part, input logic [2:0] less, input logic [2:0] little);
        return part - {5'd0, less} + {5'd0, little};
    endfunction

    // `there` plus a 256th of `share`, rounded down, stopped at 255.
    /* verilator lint_off UNUSEDSIGNAL */
    function automatic logic [7:0] added(input logic [8:0] base, input logic signed [18:0] share);
        logic signed [10:0] sum;
        sum = $signed({2'b00, base}) + 11'(share >>> 8);
        return sum[8] ? 8'hFF : sum[7:0];
    endfunction
    /* verilator lint_on UNUSEDSIGNAL */

    // ---- how many pixels are where ---------------------------------------------
    logic [CW-1:0] held;          // pixels let in and not yet written
    logic [CW-1:0] asked;         // reads taken by the memory whose answers have not come
    logic          writing;       // with blending: the finished pixels are being written
    logic          v [0:5];       // a pixel in each stage of the mix
    logic          r_valid;       // an answer, kept for a clock
    logic [15:0]   r_data;

    wire room     = (held < CW'(LIMIT));
    wire to_read  = blend && !writing;                  // the memory side is asking for reads
    wire take     = in_valid && in_ready;
    wire wrote    = req_valid && write_ready && !to_read;
    wire mix_idle = !(r_valid || v[0] || v[1] || v[2] || v[3] || v[4] || v[5]);

    assign in_ready = room && (blend ? (!writing && read_ready) : 1'b1);
    assign reading  = (asked != '0);
    assign busy     = (held != '0);

    always_ff @(posedge clk) begin
        if (rst) begin
            held    <= '0;
            asked   <= '0;
            writing <= 1'b0;
        end else begin
            held  <= held + CW'(take) - CW'(wrote);
            asked <= asked + CW'(take && blend) - CW'(rsp_valid);
            // Everything let in is finished, and nothing more can be let in
            // right now: write. When all is written: read again.
            if (!writing && blend && asked == '0 && mix_idle && held != '0 && !(in_valid && room)) writing <= 1'b1;
            if (writing && held == '0) writing <= 1'b0;
        end
    end

    // ---- pixels whose read is on the way ---------------------------------------------
    logic [AW-1:0] w_addr;
    logic [23:0]   w_color;
    logic [7:0]    w_alpha;
    logic [2:0]    w_dither;
    /* verilator lint_off UNUSEDSIGNAL */
    logic          w_valid;       // (for the proof below)
    /* verilator lint_on UNUSEDSIGNAL */

    /* verilator lint_off PINCONNECTEMPTY */
    fifo_sync #(.WIDTH(AW + 24 + 8 + 3), .DEPTH(DEPTH)) u_waiting (
        .clk      (clk),
        .rst      (rst),
        .in_data  ({in_addr, in_color, in_alpha, in_dither}),
        .in_valid (take && blend),
        .in_ready (),               // always: see `room`
        .out_data ({w_addr, w_color, w_alpha, w_dither}),
        .out_valid(w_valid),        // high when its answer is here: see the top
        .out_ready(r_valid)
    );
    /* verilator lint_on PINCONNECTEMPTY */

    // ---- the mix ---------------------------------------------------------------------
    logic [AW-1:0]      a [0:5];            // the address
    logic [23:0]        c_0;                // the pixel's colour
    logic [7:0]         alpha_0;            //   and alpha
    logic [15:0]        there_0;            // the memory's word
    logic [2:0]         t [0:3];            // the dithering number
    logic [8:0]         base_1 [3];         // part by part: what the sum starts from,
    logic signed [8:0]  term_1 [3];         //   what is added to it, times the weight,
    logic [8:0]         weight_1 [3];       //   and the weight, 0 .. 256
    logic [8:0]         base_2 [3];
    /* verilator lint_off UNUSEDSIGNAL */
    logic signed [18:0] share_2 [3];        // the product; 256 times too large
    /* verilator lint_on UNUSEDSIGNAL */
    logic [23:0]        c_3;                // mixed
    /* verilator lint_off UNUSEDSIGNAL */
    logic [23:0]        c_4;                // dithered
    /* verilator lint_on UNUSEDSIGNAL */
    logic [15:0]        c_5;                // as the memory takes it

    wire [23:0] there_w0 = wide(there_0);

    always_ff @(posedge clk) begin
        r_valid <= rsp_valid && !rst;
        r_data  <= rsp_rdata;

        // 0: a pixel and, with blending, the word at its address.
        v[0]    <= !rst && (blend ? r_valid : take);
        a[0]    <= blend ? w_addr : in_addr;
        c_0     <= blend ? w_color : in_color;
        alpha_0 <= w_alpha;
        t[0]    <= blend ? w_dither : in_dither;
        there_0 <= r_data;

        // 1: what is mixed, by the blend mode (see the top).
        // Without blending: the colour, and nothing added.
        for (int part = 0; part < 3; part++) begin
            weight_1[part] <= (blend_mode == 2'd2) ? {1'b0, c_0[8*part +: 8]} + {8'd0, c_0[8*part + 7]}
                                                   : {1'b0, alpha_0} + {8'd0, alpha_0[7]};
            if (!blend) begin
                base_1[part] <= {1'b0, c_0[8*part +: 8]};
                term_1[part] <= 9'sd0;
            end else unique case (blend_mode)
                2'd0: begin
                    base_1[part] <= {1'b0, there_w0[8*part +: 8]};
                    term_1[part] <= $signed({1'b0, c_0[8*part +: 8]}) - $signed({1'b0, there_w0[8*part +: 8]});
                end
                2'd1: begin
                    base_1[part] <= {1'b0, there_w0[8*part +: 8]};
                    term_1[part] <= $signed({1'b0, c_0[8*part +: 8]});
                end
                2'd2: begin
                    base_1[part] <= 9'd0;
                    term_1[part] <= $signed({1'b0, there_w0[8*part +: 8]});
                end
                2'd3: begin
                    base_1[part] <= {1'b0, there_w0[8*part +: 8]} + {1'b0, c_0[8*part +: 8]};
                    term_1[part] <= -$signed({1'b0, there_w0[8*part +: 8]});
                end
            endcase
        end

        // 2: times the weight (a multiplier block each). 3: added, rounded
        // down; not below 0 by what went in, and stopped at 255.
        for (int part = 0; part < 3; part++) begin
            base_2[part]     <= base_1[part];
            share_2[part]    <= term_1[part] * $signed({1'b0, weight_1[part]});
            c_3[8*part +: 8] <= added(base_2[part], share_2[part]);
        end

        // 4: dithered. (Without dithering the pattern's number is 0, and
        // nothing is taken off either.) 5: cut to the memory's 16 bits.
        c_4 <= {plus(c_3[23:16], dither ? c_3[23:21] : 3'd0,         t[3]),
                plus(c_3[15:8],  dither ? {1'b0, c_3[15:14]} : 3'd0, {1'b0, t[3][2:1]}),
                plus(c_3[7:0],   dither ? c_3[7:5] : 3'd0,           t[3])};
        c_5 <= {c_4[23:19], c_4[15:10], c_4[7:3]};

        for (int i = 1; i <= 5; i++) begin
            v[i] <= v[i-1] && !rst;
            a[i] <= a[i-1];
        end
        for (int i = 1; i <= 3; i++) t[i] <= t[i-1];
    end

    // ---- finished pixels, and the memory ---------------------------------------------
    logic          f_valid;
    logic [AW-1:0] f_addr;
    logic [15:0]   f_color;

    /* verilator lint_off PINCONNECTEMPTY */
    fifo_sync #(.WIDTH(AW + 16), .DEPTH(DEPTH)) u_finished (
        .clk      (clk),
        .rst      (rst),
        .in_data  ({a[5], c_5}),
        .in_valid (v[5]),
        .in_ready (),               // always: see `room`
        .out_data ({f_addr, f_color}),
        .out_valid(f_valid),
        .out_ready(write_ready && !to_read)
    );
    /* verilator lint_on PINCONNECTEMPTY */

    assign req_valid = to_read ? (in_valid && room) : f_valid;
    assign req_write = !to_read;
    assign req_addr  = to_read ? in_addr : f_addr;
    assign req_wdata = f_color;

`ifdef FORMAL
    // Where the pixels are, and when; not what colour they come out (that
    // is the simulation's part: sim/cocotb/test_rast_blend.py).
    /* verilator lint_off PROCASSINIT */
    logic f_past_valid = 1'b0;
    /* verilator lint_on PROCASSINIT */
    always_ff @(posedge clk) f_past_valid <= 1'b1;

    wire [CW-1:0] f_waiting  = CW'(u_waiting.count);
    wire [CW-1:0] f_finished = CW'(u_finished.count);
    wire [CW-1:0] f_mixing   = CW'(v[0]) + CW'(v[1]) + CW'(v[2]) + CW'(v[3]) + CW'(v[4]) + CW'(v[5]);
    wire          f_active   = busy || in_valid || writing;
    wire          req_ready  = to_read ? read_ready : write_ready;
    wire          f_read     = req_valid && req_ready && !req_write;

    // A read was taken in the clock before.
    logic f_new;
    always_ff @(posedge clk) f_new <= f_read && !rst;

    // For the covers: how many pixels have been written one clock after the
    // other, and whether a run of writes has ended after a long run of reads.
    logic [2:0] f_in_a_row;
    logic       f_was_full, f_run_done;

    always_ff @(posedge clk) begin
        if (rst) begin
            f_in_a_row <= '0;
            f_was_full <= 1'b0;
            f_run_done <= 1'b0;
        end else begin
            f_in_a_row <= wrote ? ((f_in_a_row == 3'd7) ? 3'd7 : f_in_a_row + 3'd1) : 3'd0;
            if (!room) f_was_full <= 1'b1;
            if (writing && held == '0 && f_was_full) f_run_done <= 1'b1;
        end
    end

    always_ff @(posedge clk) begin
        if (!f_past_valid) assume (rst);

        if (f_past_valid && !rst) begin
            // What the surroundings promise. Answers: only to reads that are
            // out (the clock after the read at the earliest, then).
            assume (!(rsp_valid && asked == '0));
            if (!$past(rst)) begin
                // The mode stays while there is a pixel here or at the door.
                if ($past(f_active)) assume (blend == $past(blend));
                // A pixel that is offered stays until it is taken.
                if ($past(in_valid && !in_ready)) assume (in_valid && in_addr == $past(in_addr));
            end
        end

        if (f_past_valid) begin
            // Every pixel let in and not yet written is in exactly one place:
            // waiting for its answer, in the mix, or finished.
            assert (held == f_waiting + f_mixing + f_finished);
            assert (held <= CW'(LIMIT));
            assert (f_waiting <= held && f_finished <= held);   // (the sum above has not gone round)
            // So neither FIFO is ever full when a pixel goes in.
            if (take && blend) assert (u_waiting.in_ready);
            if (v[5])          assert (u_finished.in_ready);

            // The pixels that wait are those whose reads are out and the one
            // whose answer has just come; and that one is there to be seen,
            // even if its read was taken only two clocks ago.
            assert (asked + CW'(r_valid) == f_waiting);
            if (f_new) assert (asked != '0);
            if (r_valid) assert (w_valid);
            if (!blend && !rst) assert (asked == '0 && !r_valid);

            // A read is asked for a pixel exactly as it is let in.
            if (!rst) assert (f_read == (take && blend));

            // While the writing goes on, everything here is finished, and
            // nothing is read.
            if (writing) begin
                assert (asked == '0 && !r_valid && f_mixing == '0);
                if (!rst) assert (blend && !in_ready && !f_read);
            end
        end

        // A request that the memory has not taken stays as it is.
        if (f_past_valid && !rst && !$past(rst) && $past(req_valid && !req_ready)) begin
            assert (req_valid);
            assert (req_write == $past(req_write) && req_addr == $past(req_addr));
            if (req_write) assert (req_wdata == $past(req_wdata));
        end

        // Reachable: without blending, pixels written one a clock; with it,
        // as many pixels read as there is room for, all of them written, and
        // then the next read.
        cover (f_past_valid && !rst && !blend && f_in_a_row == 3'd5);
        cover (f_past_valid && !rst && blend && f_run_done && f_read);
        cover (f_past_valid && !rst && blend && f_in_a_row == 3'd5);
    end
`endif
endmodule
