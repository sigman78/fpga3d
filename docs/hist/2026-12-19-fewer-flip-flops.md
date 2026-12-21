# 1,759 flip-flops that only carried values

*2026-12-19 · second step of the simplification round · follows [six timing cuts](2026-12-19-timing-cuts.md)*

Two places in the rasteriser kept values in flip-flops for no other reason than that they
were needed later. The review counted them: 1,430 that carry a pixel's depth, address and
colour alongside the division, and 400 that hold sums of two parameters. Both are gone, and
the design draws the same pixels in the same clocks.

| | Before | After |
| --- | --- | --- |
| Flip-flops (after synthesis) | 12,486 | 10,727 |
| Cells | 25,704 | 24,048 |
| Block RAM, multipliers | 150, 12 | 150, 12 |
| Seeds of eight that meet 83.33 MHz | 8 (88.9 to 91.4 MHz) | 8 (84.9 to 91.7 MHz) |

## The decisions

The user's: *"Go with simplification round"*; the plan had these two next after the timing
cuts. Mine: how (below), and that a change is kept only if every simulation gives the same
result as before and the eight seeds still meet the rule of the timing step (7 of 8).

## The interpolators: two sums that were kept (400)

An attribute that is interpolated across a triangle (depth, the colours, the texture's
three) is carried by `rast_attr`, seven times over. From one row to the next the value at
the row's first pixel takes the gradient per row, and the gradient per pixel as well if the
edge moved one pixel further. The module kept `per_row + per_px` in a register, to add
either that or `per_row` in one clock; and `per_px` or its negative in another, for the walk
to the left or right.

A row has four clocks of preparation and the interpolator used one. It now uses two: in the
second it adds `per_row`, in the third `per_px` if the edge took its extra pixel (by the
second that is not yet known: the edge's own step takes three clocks). And the walk adds or
subtracts `per_px` directly. Two registers of the attribute's width less in each of the
seven: 2 × (4 × 32 + 3 × 24) = 400. The module also lost a rule ("the parameters must be
there a clock before they are first used").

Synthesis made two adders and a choice out of "add or subtract" (159 multiplexer cells more,
the carry cells the same in number as before, the sum's adder gone). I did not try for one
adder that does both: the seeds met the clock as it is.

## The division's companions: a memory in place of 22 registers in a row (1,430)

A pixel goes into the division for u and v, 20 clocks; its depth, its address on the surface,
its colour, its dithering number and one flag (65 bits) have nothing to do with that and are
needed after it. They went from stage to stage with it: 22 registers of 65 bits.

The review's proposal was to write them into the queue's memory at stage 0 with a write
pointer of their own (one block RAM more, a wider proof of the queue). I did something
smaller: a module that is "a value, N clocks later" (`rtl/common/delay_line.sv`).

```systemverilog
always_ff @(posedge clk) place <= place + 1;

ram_dual_clock #(.WIDTH(WIDTH), .DEPTH(2**AW)) u_values (
    .wr_en(1'b1), .wr_addr(place),               .wr_data(in),
                  .rd_addr(place - (DELAY - 1)), .rd_data(out), ...
```

A memory written in every clock at a counter's place, and read at the place written
DELAY − 1 clocks ago; the memory's own clock makes it DELAY. It works because the stages
before the queue never stop: a value is needed exactly 22 clocks after it was given. (After
the queue that is not so: pixels wait there for the cache.) The queue, and its proof, are as
they were. The bit "there is a pixel in this stage" still goes through 22 flip-flops: it has
to be 0 after reset, and a memory has no reset.

The synthesis did not take a block RAM for it but the FPGA's small memories in logic cells
(32 values of 65 bits): no block RAM more.

## Checks

- The delay line has a proof (`formal/delay_line.sby`): for delays of 2, 5 and 8, what
  comes out is what went in that many clocks before, compared with registers in a row kept
  by the proof. Two deliberate faults (read one place later, one earlier) make all three
  fail.
- The simulations compare every memory write with the model, in three builds of the
  rasteriser and in the whole system: the same after the first change and after both.
- `make check`: 89 tests, 49 proofs (four more: the delay line's).
- Timing, eight seeds: after the interpolators 8 of 8 (85.8 to 92.3 MHz); after both: 8 of 8
  (84.9 to 91.7). Not faster: the slowest seed is 4 MHz lower than after the timing step,
  in the SDRAM controller's decision, which neither change touches. The slowest path on
  five seeds is still the trilinear filter.
- Bitstream with seed 7: 90.15 MHz. On the board: link test, the self-test of 32 MB,
  `memtest`, `gfx.py check`, `raster.py check --rounds 8` with seeds 1 to 3 and `--screen
  --rounds 3`: all ok, `STATUS` 0. The demo: 300 frames at 59.5 a second, 1.74 ms of
  drawing a frame, as before.

## What went wrong

- **One bit was used at stage 0.** The count of pixels (`pixel_in`) looks at the flag "here
  for the first time" in stage 0, which no longer existed there; the lint said so. It has
  one flip-flop of its own now.
- **The proof's comment claimed more than the proof.** I wrote "whatever the counter and
  the memory start with"; the counter starts at 0 by its declaration, so the proof says it
  for the memory only. Comment corrected.
- **A fault that did not apply.** The third deliberate fault for the delay line (a memory
  half the size) was never put in: my `sed` line had a `/` in the wrong place, the file was
  unchanged, and the run reported four passes. I count two faults, not three.

## What is not done

From the review's list of simplifications, still open: the stages after the queue carry the
same 65 bits through 15 more stages (they can be dropped there, so it is not a plain delay);
the block RAMs' own output registers in place of fabric ones (2,224 flip-flops, needs a
vendor primitive with a twin for simulation); the reciprocal at two digits a clock (the
review calls it a risk); a handful of small ones (about 150 flip-flops); the cache's `C_TAG`
state; one exit for a pixel that is not drawn; the test benches' repeated parts.

## Angles for a write-up

- "Needed later" is not a reason for a register per clock: a fixed wait is a memory and a
  counter.
- Why it works before the queue and not after: a delay line needs a pipeline that never
  stops.
- A valid bit wants a reset, data does not.
- The tool chose logic-cell memory over a block RAM by itself.
- Two sums kept in registers for ten nanoseconds' sake, in a place with three clocks to
  spare.
