# Alpha blending, brought back

*2026-12-20 · on the board; 8 of 8 seeds meet 83.33 MHz · `rtl/rast/rast_blend.sv`, `rtl/rast/rasteriser.sv` · follows
[parked](2026-12-19-alpha-blend-parked.md)*

Alpha blending was built on 2026-12-19 and parked the same day: it worked in simulation, and
three of eight placements met the clock. It is in the design now, and on the board: 32 million
blended pixels a second against 75 million opaque ones.

## The decision

The user's: "bring back alpha blending work from branch and continue with it", after the depth
state. Mine, on the way:

- **Ported by hand, not rebased.** The branch was 40 commits behind. Its two mode bits (10 and
  11) had since gone to trilinear filtering and edge setup, the engine's last stages had been
  renumbered for the trilinear mix, the dithering had been redefined, and the terminology pass
  had renamed many of the names in its tests. The new unit, its proof and its
  unit test came over as files; the changes to the engine, the register block, the top, the
  model, the library and the tests were made again on today's code, with the branch's diff
  beside them.
- **Its state is a register of its own, `RAST_BLEND` at +0x58**, not mode bits: bits 7:0
  alpha, bit 8 blending on, bit 9 additive. The branch had two mode bits and an `ALPHA`
  register. One register is one write to switch a translucent material on with its alpha, and
  it sits beside `RAST_DEPTH`, which was made the same way a few hours before.
- **The demo's glass ball only where the design has blending** (`has_blend(link)`), so the
  demo runs unchanged on the bitstream that is on the board.

## What it is

A translucent pixel is mixed with what the framebuffer has at its place:

    weight = alpha + (alpha >> 7)                          0 .. 256
    part   = there + (((part - there) * weight) >> 8)      over what is there
    part   = min(255, there + ((part * weight) >> 8))      additive

for red, green and blue, with `there` the framebuffer's word widened to 8 bits a part. Alpha is
one value for all the pixels of a triangle. Dithering comes after the mixing.

So a blended pixel is a read and a write where a pixel used to be a write. The SDRAM does
reads next to each other, or writes next to each other, at one a clock, and loses clocks
whenever it changes over. `rast_blend`, between the engine's pixel FIFO and the memory, works in
runs for that reason:

```
in --+--> read request ------------------> memory
     |                                       |
     +--> waiting (a FIFO) --+               | the word there
                             v               v
                            mix: 6 stages (widen it; multiply; add; dither; cut)
                             |
                             v
                          finished (a FIFO) ---> write request --> memory
```

It reads for as long as pixels keep coming and it holds fewer than 56; when every answer is
in and no pixel is at the door, it writes all it has; then it reads again. Without blending a
pixel goes straight into the mix, which leaves its colour alone, and nothing is read.

Two things in the surroundings make that safe:

- **Answers carry no name, and two units read**: this one and the texture cache.
  `rasteriser.sv` never lets both have reads on the way. The cache's reads wait while this
  unit's are out, and this unit's wait while the cache is fetching.
- **Two pixels at one address are never read in one run.** Within a triangle every pixel has
  its own address, and a triangle does not start before the one before it is written (the
  rasteriser's `busy` now includes this unit). A second pixel at the same place read before the
  first was written would be mixed with the wrong colour.

## What changed against the branch

| | On the branch | Now |
| --- | --- | --- |
| State | mode bits 10, 11; `ALPHA` at +0x44 | `RAST_BLEND` at +0x58 |
| Dithering in the unit | pattern number added, stopping at 255 | today's: the part put on the memory's scale first (a 32nd taken off, for green a 64th), then the number added; needs the mode's dithering bit as an input |
| "Depth only" | did not exist | such a pixel never reaches the unit: no read, no write |
| Library | `blend(on, alpha, add)` | the same; `make_levels` saves and restores the state; `has_blend(link)` |
| Demo | a ball of glass | the same, through `draw_solid(back=)`, which also works for a mesh that the FPGA culls by winding |
| Between the engine's FIFO and the unit | nothing | a pipeline register in both directions (`u_pixels`): see "Timing" |
| Board check | random blending | the same, and random depth state, each only where the design has it |

## Checks

- The model's test of the arithmetic against exact fractions, from the branch, on the new
  register; one more for the glass ball: far side first and near side second, every pixel of
  the outline read exactly twice, the same picture as vertices and as indices.
- The unit against the model's arithmetic with a slow and a fast memory and engine
  (`test_rast_blend.py`), and its control proved (`formal/rast_blend.sby`): every pixel let in
  is in exactly one place until it is written, neither FIFO can be full when a pixel goes in,
  the pixel an answer is for is waiting when it comes, nothing is read during a run of writes.
- The whole rasteriser against the model: `blended` (three surfaces, three memory speeds,
  textured so that the cache's reads and the blending's meet), blending mixed into
  `any_parameters`, and the bench now checks for every memory answer that it goes to the unit
  that asked.
- `make check`: lint of 49 modules, the tests, the video simulation, 15 proof job files (the
  new one among them): all pass.

## Timing

Eight placements each:

| | Meet 83.33 MHz | Slowest | Middle | Mean | Fastest |
| --- | --- | --- | --- | --- | --- |
| On the branch, 2026-12-19 | 3 of 8 | 77.4 | | | 86.8 |
| Without blending, today (after the display fetch's register) | 8 of 8 | 84.52 | 90.31 | 89.93 | 93.22 |
| Blending as it came from the branch | 3 of 8 | 79.83 | 83.06 | 83.29 | 86.36 |
| With a register between the engine's FIFO and the unit | **8 of 8** | 85.24 | 89.09 | 89.46 | 94.30 |

As ported, it was three of eight again, and this time the paths that failed were the unit's
own, both at its door:

- The engine's pixel FIFO is a block RAM, whose word comes about 6 ns into the clock. For a
  blended pixel the unit sends that word's address on to the memory as a read request in the
  same clock: block RAM, two multiplexers, and a register on the other side of the
  rasteriser (`u_fifo.mem` to `u_arbiter.req_addr`, 12.5 ns in the worst placement).
- Whether the pixel is taken goes back the other way in the same clock: from the texture
  cache's state and the memory's `ready`, through the unit, to the FIFO's read address
  (`u_cache.state` to `u_fifo.mem`, seven levels and 79 % routing).

A `pipe_reg` with both directions registered (two words of storage, 51 bits each) between the
FIFO and the unit cuts both. A pixel in it is counted by neither side, so its `valid` is part
of the rasteriser's `busy`. The unit's proof did not change: it only assumes that a pixel
offered stays until it is taken, which the register keeps.

On the branch the reading of the seed table was that the paths that failed were old ones.
Those old ones have been cut since (the review's cuts, and the display fetch's this
afternoon), which is what made the unit's own show.

## What went wrong on the way

- **A test bench with two memories.** `make check` failed in one test of the four full runs,
  with an `IndexError` in the bench. That test makes a second `Bench` on the same design, and
  the first one's memory task went on running beside it, each with its own random "ready";
  only the newer one's reaches the design. The old task had always disagreed about which
  requests were taken. Nothing depended on it until the bench began to keep a list of who
  asked for each request. A new bench now cancels the one before it.
- **A log that vanished.** Two background commands started in one line, one of which removed
  old logs first: the removal ran after the other had created its log. The seed table was
  made again from the placements' own logs.

## Faults put in

Ten, one at a time, each against the unit's test and five of the rasteriser's tests:

| Fault | Caught by |
| --- | --- |
| The weight is alpha, not alpha + alpha[7] | unit test; `blended`, `any_parameters` |
| Additive blending does not stop at 255 | the same |
| Green is dithered without its 64th taken off | the same, and `textured_triangles` |
| "Over" with the difference the wrong way round | unit test; `blended`, `any_parameters` |
| The texture cache is given the blending's answers as well | `blended`, `any_parameters` |
| A blending read may go out while the cache is fetching | the same |
| `busy` does not cover the pixel register | the same, and `indexed_triangles` |
| `busy` does not cover the blend unit | 10 of the 11 tests |
| The dithering number is the next pixel's | `blended`, `any_parameters`, `textured_triangles` |
| A run of writes may start while answers are still due | **no simulation; the proof** (bounded check, with a trace) |

The last one is a fault that leaves every pixel right: answers that arrive during the writes
are mixed and written all the same. It only breaks the rule that reads and writes do not
alternate, which is the unit's reason for being, and which the proof states and the
simulations do not measure tightly enough to see.

## On the board

Loaded into the FPGA's SRAM (88.08 MHz at the default seed; 13,466 flip-flops).

- **The board against the model**, `raster.py check`: 5 rounds with seed 1, then 40 rounds in
  each of the four submission formats with seeds drawn at random (283, 588, 808, 71), and 20
  more with seed 77: every round and every drawn-texture test "ok". In those 20 rounds
  blending was switched on 59 times and a depth compare function set 83 times.
- **What a blended pixel costs**, two triangles that fill 320x240, ten times, setup on the PC:

  | | Clocks a pixel | Million pixels a second |
  | --- | --- | --- |
  | Opaque, one colour | 1.11 | 75.2 |
  | Opaque, shaded and dithered | 1.11 | 74.9 |
  | Alpha blending | 2.59 | 32.1 |
  | Additive blending | 2.59 | 32.2 |

  A blended pixel is a read and a write, and the changes between runs of reads and runs of
  writes: 2.3 times an opaque one. The opaque pixel did not get slower for going through the
  unit.
- **The demo** with its ball of glass (80 faces, drawn twice: far side, near side): 59.5 frames
  a second, 91.7 triangles a frame, the FPGA busy 3.5 ms a frame (21 %), against 11.8
  triangles and 1.96 ms without the ball. Most of the difference is triangle setup for 80 small
  triangles, not blending. Frames read back from the board's memory show the crate through the
  ball.

## A bug of mine in the demo, found on the board

The loop that draws the ball's two sides was written `for back in (True, False)`, and `back` is
also the demo's name for the page being drawn. After the loop it was 0 every time: the first
frame went to page 0 and was shown, and every frame after it was drawn into page 1 while page
0 stayed on the screen. The frame rate and the counters looked right. I found it because I
could not see the monitor and read the two pages back from the memory to look at them: one of
them was the first frame. No test runs the demo's loop. The loop's variable has another name
now.

## Tune-up, tried and not kept: longer batches of memory reads and writes

The blend unit reads a batch of framebuffer words from the SDRAM, then writes the batch back
mixed. The SDRAM does one access a clock within a batch and loses clocks at every changeover
between reads and writes, and so does the unit (the last answers have to come back and the six
mix stages have to empty before it writes). A batch was at most 56 pixels, because the unit's two
FIFOs held 64. They are a parameter of the rasteriser now (`BLEND_FIFO`), and I built the board's
design with 512: a batch of up to 504 pixels. One test run keeps them at 16, so that "the unit is full" still
happens all the time somewhere.

Measured on the board, ten full screens:

| | Batches of 56 | Batches of 504 |
| --- | --- | --- |
| Opaque, clocks a pixel | 1.11 | 1.05 |
| Blended (over or additive), clocks a pixel | 2.59 | 2.13 |
| Blended, million pixels a second | 32 | 39 |

Two accesses a pixel is the floor on this memory; 2.13 is close to it. (Why the opaque pixel got
faster too I have not looked into: it takes the same way through the unit, through the larger
FIFO.)

What it does not help: small triangles. 960 triangles of 24 pixels each took 4.26 clocks a pixel
opaque and 6.38 blended. That is about 50 clocks a triangle more, and it is not the memory: a
blended triangle's pixels are read, mixed and written before the next triangle may start, and
that wait is per triangle whatever the batch size.

The price is timing margin. The FIFOs are block RAM at this size, a block RAM's word comes late
in its clock, and the finished pixels' FIFO feeds the memory request directly:

| | Seeds that meet 83.33 MHz | Slowest | Mean |
| --- | --- | --- | --- |
| Batches of 56 | 8 of 8 | 85.24 | 89.46 |
| Batches of 504 | 7 of 8 | 82.60 | 85.76 |

That meets the project's rule (7 of 8), with less room than before. At 64 entries the FIFOs are
LUT RAM, whose word comes early in the clock; that is the whole difference.

**Not kept.** The user asked whether this was a premature optimisation, and by the numbers it is:
18 % for large blended triangles only, nothing for the small ones that the 10,000-triangle goal
is about, paid with margin just before per-pixel alpha adds logic to the same paths. The
parameter stays, the board's design is back at 64, and the measurement is here for the day it
is wanted (then with a register after the finished pixels' FIFO).

## Not done

- Alpha per vertex, alpha in textures, an alpha test.
- What blending costs in the 10,000-triangle proposal: a triangle's pixels now have to be in
  the memory before the next triangle starts, which is the wait that proposal wants to remove.
  Removing it needs the same answer for blending as for the depth buffer: a second pixel at an
  address that is still on its way has to wait.
- The branch `alpha-blend-2` is local: not merged into main, not pushed.
