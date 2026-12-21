# Alpha blend: built, proved, and parked for timing

*2026-12-19 · Phase 6, the last item on its list · follows [fog](2026-12-19-fog.md)*

Alpha blending was built in one sitting and works in simulation. It is not in the design. With
it, three of eight place-and-route seeds meet the clock, and other features are waiting for
the same margin. The work is on the local branch `alpha-blend` (commit `c639dbb`).

## The decisions

The user's request was *"Lets proceed with alpha, fog etc"*. I did fog first and blending
second, and designed the blending. While I was building it, the user wrote three times:

- *"If the alpha blending adds too much of complexity with all read back machinery, perhaps we
  can skip it -- use some sort of alpha test/mask instead."*
- *"I mean we can postpone true alpha blending, if that does not fit our budget/timings now"*
- *"we have more important features to squeeze in, like trilinear mips or non square textures"*

By then the unit was written and passing, and its first build had missed timing on every seed.
I answered with a limit: one round of fixes that I already had in hand, and blending stays
only if at least half the seeds then pass. Three of eight passed. So it is parked, by the
user's rule (postpone if it does not fit) and my number for "fit".

## Why blending is different from everything before it

Until now a pixel was one memory write. A blended pixel must first read what is in the
picture at its place: a read and a write. The SDRAM does reads next to each other, or writes
next to each other, at one a clock, and loses clocks whenever it changes from one to the other.
Reading and writing pixel by pixel would pay that for every pixel.

So the unit (`rtl/rast/rast_blend.sv`, between the engine's pixel FIFO and the memory) works in
runs:

```
in --+--> read request ------------------> memory
     |                                       |
     +--> waiting (a FIFO) --+               | the word there
                             v               v
                            mix (widen it; multiply; add; dither; cut)
                             |
                             v
                          finished (a FIFO) ---> write request --> memory
```

It reads for as long as pixels keep coming, up to 56. Each pixel waits in a FIFO for its
answer; answers come in the order of the reads, so the oldest waiting pixel is the one an
answer belongs to. When all answers are in and no pixel is at the door, it writes everything it
has finished, then reads again. In the unit's test, 2000 blended pixels took 4506 clocks with
71 changes between reading and writing (a memory that answers in 2 to 7 clocks; the real one
was never tried).

The mixing, per colour part, with `alpha` 0 to 255 for a whole triangle:

```
weight = alpha + (alpha >> 7)                          0 .. 256
over:    there + (((part - there) * weight) >> 8)
add:     min(255, there + ((part * weight) >> 8))
```

The dithering and the cut to 16 bits moved out of the engine into this unit, because the
mixing wants 8 bits a part and the dithering comes after it. So the engine's FIFO carries a
24-bit colour and the dithering number, and unblended pixels go through the same mix with
nothing added.

**Two readers, one port.** The texture cache also reads from the memory through the
rasteriser's port, and the memory's answers carry no name. So the two are kept apart in time:
the cache's reads wait while a blended pixel's answer is on the way, and blended pixels are not
read while the cache is fetching. The test bench notes who asked for each read and checks that
each answer goes to that one.

## What went wrong on the way

- **`inside` is a reserved word** in SystemVerilog. My counter of the pixels inside the unit is
  called `held`.
- **My test's driver hung** on the first run (a loop that could offer a pixel forever). I
  rewrote it with a limit on the clocks, which it should have had from the start.
- **A check in the bench that sampled after the edge.** "An answer came and its pixel was not
  waiting" fired a few times per run. The hardware was right: I looked at the FIFO after the
  clock edge that had already taken the pixel out. The check now sits where the answer is
  given.
- **Three slips in my expected numbers** in the library's test (half of white over black is
  132, not 123, after the cut to 5 bits; a 3-wide triangle has 3 pixels, not 6; at equal depth
  nothing is drawn). The model was right each time.
- **The proof's first invariant could go round.** "Pixels held = waiting + mixing + finished"
  is true of impossible states too, if the sum overflows its 5 bits (16 + 16 = 0). Induction
  found that. Each part is now also bounded by the total.
- **A bounded check that would not finish**: 27 steps in 11 minutes, because the solver was
  given the three multipliers. The proof for all time takes seconds (it does not need to
  unroll far), so the bounded check is now 16 steps.

## Timing: the reason it is parked

| | seeds that meet 83.33 MHz | range |
| --- | --- | --- |
| Before (fog) | 7 of 8 | 83.1 to 92.1 |
| Blending, first version | 0 of 8 | 74.7 to 80.4 |
| Blending, two more register stages | 3 of 8 | 77.4 to 86.8 |

The first version had two long paths of its own, which were mine to fix:

1. The memory's answer went straight into the waiting FIFO's read address, after the memory
   arbiter's own logic in the same clock. Now the answer is kept in a register for a clock
   first. (This also relaxed what the unit asks of the memory: an answer may come the clock
   after its read.)
2. `ALPHA` → weight → multiply → add → clamp in one clock. Now the weight is a register and
   the multiply has a clock to itself.

After that, the seeds that still fail do so on **paths that are not in the new unit**: the
SDRAM controller's refresh counter to its address pins (seeds 1, 5, 8), and the texture cache's
miss (seed 2). They are the paths that limited the step before the fog. More logic on the chip
makes their routes longer.

So blending is not slow in itself; the design has no margin left for it. Resources were not
the problem: 154 of 208 block RAMs (+4), 12,765 flip-flops (+728), 15 multiplier blocks (+3).

## What was and was not checked

- The unit alone: every word written compared with the model's arithmetic, for random pixel
  streams, with engine and memory fast and slow; reads and writes in the pixels' order; runs.
- The rasteriser against the model on both builds, at three memory speeds: every write, every
  cache read and every blending read, each read's answer to the one who asked.
- The library's test: exact fractions, both modes, with shading, texture, fog and dithering.
- The proof of the control logic (no pixel lost or doubled, neither FIFO can be full, the
  waiting pixel is there when its answer comes, nothing is read while writing), for all time.
- **Not done:** the board. No mutation round (78 faults were written, the run was stopped when
  the source changed). `make check` as a whole was not re-run after the two register stages.

## To bring it back

The branch is whole: model, hardware, library (`Raster.blend(on, alpha, add)`), a ball of glass
in the demo, tests, proof, documents. What it waits for is the simplification round's work on
the old timing paths. Then: rebase, `make check`, the mutation round, the board.

Not built in either case: an alpha per vertex, alpha in a texture's texels, an alpha test. And
noted as a cheap stand-in: a stipple mask, which throws a share of the pixels away by the
dithering pattern and needs no reads.

## Angles for a write-up

- The first feature that reads the framebuffer, and why that is a different kind of feature.
- Runs of reads and runs of writes: designing around what the memory is good at.
- Two readers on a port whose answers carry no name.
- Setting a limit before the result is in: "half the seeds, one round of fixes".
- A proof that is true of impossible states: the sum that goes round.
- When the feature is fine and the chip is full: whose timing path is it?
