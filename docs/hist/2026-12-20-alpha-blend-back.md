# Alpha blending, brought back

*2026-12-20 · simulation, and placed and routed: 8 of 8 seeds meet 83.33 MHz · `rtl/rast/rast_blend.sv`, `rtl/rast/rasteriser.sv` · follows
[parked](2026-12-19-alpha-blend-parked.md)*

Alpha blending was built on 2026-12-19 and parked the same day: it worked in simulation, and
three of eight placements met the clock. It is in the design now.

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

## Not done

- **Not on the board.** Loading it blanks the monitor for a moment; it waits for the user's
  word. Until then the demo's glass ball and the check's blending stay off by themselves.
- **No fault-injection round on the unit**, as on the branch.
- Alpha per vertex, alpha in textures, an alpha test.
- What blending costs in the 10,000-triangle proposal: a triangle's pixels now have to be in
  the memory before the next triangle starts, which is the wait that proposal wants to remove.
  Removing it needs the same answer for blending as for the depth buffer: a second pixel at an
  address that is still on its way has to wait.
