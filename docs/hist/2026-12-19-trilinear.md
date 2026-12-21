# Trilinear filtering: every pixel goes through twice

*2026-12-19 · Phase 6, part 9 · follows [alpha blend, parked](2026-12-19-alpha-blend-parked.md)*

A pixel can now be a mix of two mip levels of its texture, the two nearest to its size on the
screen. The line across a floor where one level gives way to the next is gone.

| With | Without |
| --- | --- |
| ![with trilinear](2026-12-19-trilinear-with.png) | ![without trilinear](2026-12-19-trilinear-without.png) |

Both pictures are read back from the board's memory: the same frame, without fog and with the
floor's level as the rule has it, so that the lines show. Without trilinear filtering, the
joints between the tiles change their sharpness in steps towards the back; with it, gradually.
In a still it is a small difference. In motion the steps are lines that stay where they are
while the floor slides under them.

## The decision

The user's, while I was building the alpha blend: *"I just noticed that our mipmap filtering
is bilinear, i.e. not tri-linear. Can we add tri-linear (optionally enabled) too?"*, and later
*"we have more important features to squeeze in, like trilinear mips or non square textures"*.
How it is done is my choice. I named two ways and recommended the first:

1. **Eight texels a pixel**: four from each of two levels, and a mix of the two results.
2. **One level per pixel, chosen by the level's fraction plus the dithering pattern.** Nearly
   free, and it hides the lines, but it is a pattern and not a mix.

## The problem with eight texels

The texture cache answers four texels a clock: it is four memories, one for each combination
of the lowest bits of u and v, and a pixel's four texels are always one from each. Eight
texels do not fit that. Twice the cache was not an option (it is 68 of the chip's 208 block
RAMs).

So a pixel goes through the pipeline **twice**, in two clocks after each other:

```
the walk stays at the pixel for two clocks
   first visit:  level L      ... cache ... texture colour ──> kept, and the visit ends
   second visit: level L + 1  ... cache ... texture colour ──> mixed with what was kept ──> on
```

- The level-choice unit (`rtl/rast/rast_persp.sv`) has a new input, `up`: give the level after
  the pixel's own. And a new output: the sixteenths of a level that the whole levels leave
  over. These were worked out all along (the level is counted in sixteenths) and dropped.
- A new stage after the texture's bilinear filter (stage 33) keeps the first visit's colour
  and drops that visit; the second visit is mixed with what was kept:
  `own + (((next - own) * sixteenths) >> 4)`.
- Everything in between is as it was. The second visit is a pixel like any other to the
  queue, the cache and the miss handling.

Nothing is drawn twice. What happens twice is the looking up of texels: the texture's part of
the pipeline samples two levels, one per clock, and blends them. From the mix on it is one
pixel again, with one depth test and one memory write. (The user asked just that when I wrote
"goes through twice": *"you mean TMU samples 2 texture levels and blends?"* Yes.)

**Why the kept colour is always the right one.** A cache miss can separate the two visits by a
hundred clocks: the second one misses, waits for the fetch and is given again by the queue,
while the first one is already past. But pixels stay in order whatever the cache does (that
is what the queue is for), so between a first visit and its second no other first visit can
reach stage 33. One register is enough.

**Where there is nothing to mix**, at the last level and where the texture is enlarged (below
level 0), both visits take the same level and the fraction is 0. The mix of a colour with
itself is that colour, so no special case was needed for the result; the level unit says
"same level, fraction 0" there so that the second visit does not fetch a level it has no use
for.

**The library's half level.** For one level per pixel, the library adds half a level to what it
works out, because the FPGA rounds down and the nearest level is wanted. For trilinear filtering
between the two levels around the right level, the level is wanted as it is. So with trilinear
on, the half is not added. Without this the picture would be half a level too blurry everywhere,
and nothing in the hardware tests would notice: it is the PC's number.

## What it costs

| | before | with trilinear |
| --- | --- | --- |
| Pipeline stages | 39 | 40 |
| Flip-flops | 12,037 | 12,300 |
| LUTs | 13,619 | 13,951 |
| Block RAM, of 208 | 150 | 150 |
| Multiplier blocks | 12 | 12 |
| Seeds that meet 83.33 MHz | 7 of 8 (83.1 to 92.1) | 6 of 8 (79.5 to 91.8) |

The build's seed was 8, which is now one of the two that fail (79.46 MHz). It is 7 now
(91.77 MHz). I did not look for why seed 8 fails.

In time, on the board, the demo with two solids (900 frames each):

| | busy per frame | clocks per pixel | frames per second |
| --- | --- | --- | --- |
| Without (`--no-trilinear`) | 0.82 ms, 4.9% | 1.18 | 59.6 |
| With | 1.53 ms, 9.1% | 2.20 | 59.5 |
| With, three solids | 1.70 ms, 10.1% | 2.22 | 59.5 |
| With, `--live` | 2.08 ms, 12.4% | 2.69 | 59.5 |

The user asked what the main part of the extra time is. It is the second visit and nothing else:
59,200 clocks more for 57,997 pixels, 1.02 a pixel. The cache adds nothing (0.3 blocks fetched a
frame): the next level is a quarter the size and is in the cache already. In the simulation the
same: 5,888 pixels drawn with trilinear filtering cost between 5,888 and 5,992 clocks more than
without (a test holds it to that).

It is more than it would need to be. Every textured pixel is doubled, also the fifth that then
fail the depth test, and those where there is nothing to mix. And the demo switches it on for
everything, though only the floor shows lines. Since the rasteriser is idle nine tenths of a
frame and the serial line is what limits the demo, I left it.

## What went wrong on the way

Little. The hardware matched the model on the first run, in both builds.

- **`tri` is a reserved word** in SystemVerilog (a kind of net), as `inside` was a few hours
  earlier. The signal is `trilin`.
- **Three slips in my own test** (texture coordinates that were not pixel for texel; an
  example at 2.9 texels a pixel that sat on the border between two levels).
- **The mutation round found four gaps.** Three were faults that make the hardware slower and
  nothing else: sending a pixel through twice where there is nothing to mix (a texture set
  without its mip levels, mip levels not in use, no texture at all) gives the same picture, the
  same reads and the same counters. No comparison with the model can see that. A check of the
  clocks now does: such triangles must take exactly as long as with trilinear filtering switched
  off. The fourth was in the model, for a mode that the library never sends (the mode's bit for
  mip levels, with a texture that has none); the test now sends it.

## Checks

- The level unit alone, against the model: 30,000 pixels with levels at and beside every
  border, half of them asking for the next level; all 16 fractions; the corners (below 0, the
  last level, no mip levels).
- The library's test: for mip levels of one colour each, every level and every fraction against
  exact fractions; which texels are read, and in which order; the three cases where it must
  change nothing; the library's level with and without the half; a floor in perspective, where
  the largest step between neighbours is 255 with one level and at most 132 with trilinear
  filtering; a drawn texture's mip levels with the mode on.
- The rasteriser against the model, write for write, fetch for fetch, counter for counter: a
  test of its own (triangles in perspective through the levels and with named levels and
  fractions, filtered and not, three textures of which two share places in the cache, trilinear
  filtering switched in between) on three surfaces at two memory speeds, and the mode bit in the
  random-parameters test. Both hardware builds.
- `make check`: lint, 77 tests, 42 proofs.
- Mutation round, 72 small deliberate faults: 66 caught at once, four gaps closed (above), two
  change nothing (a reset of a flag that is always clear by then; the kept colour also
  overwritten by second visits, just when it has been used).
- On the board: link, memory and 2D checks; `raster.py check` with seeds 1, 2, 3 (trilinear
  filtering switched at random among the random triangles), also on screen; the demo with and
  without, with three solids, with the live texture. No bytes dropped.

## What is not built

- **A second sampler**, so that both levels are looked up in one clock. The user asked whether
  the two clocks are a limit of the memory bus. They are not: the cache's four memories are each
  read once a clock, and each has a second port that only the filling uses. Reading through it
  would need a second tag lookup and a second bilinear filter, and a miss of either lookup would
  have to give both again. Not now: the time is there, the timing margin is not.
- **Two places per block in the cache** (2-way), which the user asked to have noted with the
  second sampler. Measured earlier, it bought almost nothing at the same size. With two levels
  of a texture needed per pixel it matters more: the two can throw each other out where they
  share a place (a texture with mip levels over 1024 blocks, or textures placed by hand), and a
  second sampler, which needs both answers in one clock, would then be stuck and not just slow.
  The plan has the details; the first step would be the cache study with trilinear on.
- **Skipping the second visit where it adds nothing.** The fraction is known only five stages
  into the pipeline, after the walk has decided. The PC could leave the mode off for triangles
  that are enlarged everywhere.
- **The dithered choice of level**, as a cheap mode: one visit, half the time.
- **A level per direction** (anisotropic filtering): the floor's level still goes by the
  direction in which the texture is squeezed most.

## Angles for a write-up

- A cache that answers four texels a clock, and a filter that wants eight: go through twice
  instead of building twice.
- One register for "the other half", and why order is what makes it safe.
- A number that was computed all along and thrown away.
- Faults that only cost time: what a comparison with a model cannot see, and a mutation round
  that says so.
- Half a level: where "round to nearest" lives when the hardware rounds down, and why it has
  to move when the filter changes.
- Reserved words: `inside` and `tri` in one afternoon.
