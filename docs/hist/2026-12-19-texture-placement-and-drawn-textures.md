# Where textures go, textures that are drawn, and counters

*2026-12-19 · Phase 6, part 7 · follows [the texture cache](2026-12-19-texture-cache.md)*

The texture cache of the step before left two problems that I had named and not solved, and a
question from the user turned up a third thing that was missing.

1. **Textures could push each other out of the cache**, depending on where in the memory they
   happened to be. Now the cache is twice as large, and the PC's library places textures so
   that it cannot happen while they fit.
2. **A picture that the rasteriser drew could not be used as a texture**, because textures are
   in Morton order and surfaces were row after row. Now a surface can be in Morton order too,
   and the rasteriser draws a texture's mip levels itself.
3. **Nothing on the board said where the time went.** Now six counters do.

| | before | now |
| --- | --- | --- |
| Blocks the cache keeps | 512 | 1024 |
| Block RAM for the cache | 36 | 68 |
| Block RAM in all, of 208 | 118 | 150 |
| A 256×256 texture all over the screen, fetches per frame (model) | 1097 | 6 |
| Eight 64×64 textures drawn together, fetches per frame (model) | 1851 at round addresses | 0, placed by the library |
| A drawn picture as a texture | no | yes, with its mip levels |
| Counters on the board | 1 (blocks fetched) | 7 |
| Place-and-route seeds that meet 83.33 MHz | 8 of 8 (85 to 97 MHz) | 4 of 8 (77 to 90 MHz) |

The last line is the price, and it is said plainly further down.

## The decisions

After the cache step the user asked how to deal with the two problems: *"Lets first discuss how
to address problems you mentioned: cache collisions/evictions and fb reuse. Also do we have
cache flush op in case of texture update"*. The flush existed (one register bit). For the
collisions I gave three options: a placement helper on the PC (no hardware), a larger cache
(block RAM that was free), a cache with two places per block (more logic, slower lookup). For
the drawn picture: a Morton-order target mode, or a copy command that reorders.

The user's answer: *"Do both - helper, test, 1024 block. Yes lets create optional Morton order
target"*. The 2-way cache was not chosen, and the measurement below says that was right.

While that was being built the user asked: *"Do we have hw counters for debugging to monitor
rasteriser and cache stats?"* The honest answer was: one. I proposed a set of six and said I
would build them unless told otherwise; that part is my call, not a request.

## Measuring before building: the cache study

`sim/models/cache_study.py` draws a few scenes on the reference model, notes for every textured
pixel which blocks the hardware's cache would be asked for, and plays that list to caches of
several sizes and kinds. It needs no board and no simulator and runs in 19 seconds. For that the
part of the tests that predicted the hardware's fetches moved into the model proper
(`CachedRasterModel`, with the size and the number of places per block as parameters).

Fetches in every frame after the first (a fetch is about 1 microsecond):

| Scene | 512 blocks | 1024 blocks | 512, 2-way | 1024, 2-way | 2048 blocks |
| --- | --- | --- | --- | --- | --- |
| The demo (213 different blocks) | 1 | 1 | 1 | 1 | 1 |
| One 256×256 texture, 1 texel a pixel, over the screen | 1097 | 6 | 1006 | 6 | 6 |
| The same at 3 texels a pixel (drawn from a smaller mip level) | 0 | 0 | 0 | 0 | 0 |
| 8 textures of 64×64, 0x8000 words apart | 1851 | 1763 | 1811 | 1811 | 1233 |
| The same 8, one right after the other | 583 | 0 | 529 | 0 | 0 |
| 16 textures, one right after the other (929 blocks) | 1445 | 545 | 1537 | 562 | 9 |

What it says:

- **Size and placement decide.** The large texture needs 1024 blocks and gets them; the eight
  textures need to be next to each other and not at round addresses.
- **Two places per block buy almost nothing at the same size** (1006 against 1097, 529 against
  583), and sometimes cost (1537 against 1445). The conflicts here are not two blocks fighting
  over one place; they are whole textures laid over each other, or more blocks in use than the
  cache has.
- **Round addresses are the worst case.** 0x8000 words is 512 blocks: with 512 places, block n
  of every texture wants the same place. That is what a person does by hand, and what the demo
  did (its textures were 0x2000 words apart, which happened to be harmless at 64×64).

## The placement helper

Which place a block has in the cache is the lowest ten bits of its number (address / 64). Blocks
whose numbers follow each other therefore never share a place, up to 1024 of them. So:

```python
textures = Textures(r, 2 * 320 * 240)      # behind the two pages
crate = textures.add(picture)              # into the memory, in the right order; the FPGA is told
r.texture(crate, filter=True)
```

`Textures` puts each texture right after the one before, each from a new block. `add` writes
the words and tells the FPGA that texture words changed, in one call, so the flush cannot be
forgotten. `room` only reserves a place, for a texture that will be drawn. `crowded` says when
the textures are more than the cache keeps: then some share a place, which is slower and never
wrong.

A test draws eight textures on rectangles next to each other, twice. Placed by `Textures`, the
second pass fetches nothing. At round addresses, every rectangle fetches again.

## A surface in Morton order

One mode bit (bit 8). With it, pixel (x, y) is at the surface's address plus the bits of x and y
in turn, where otherwise it is at plus y × width + x. In the hardware that is one choice, at the
first stage of the pipeline:

```systemverilog
pa[0] <= morton ? {1'b0, in_turn(px[9:0], row_now)} : at;
```

`in_turn` is wiring. Everything behind it takes the pixel's number as it comes: the memory
address is the surface's address plus the number, and the place in the depth buffer is the
number. No stage got wider and none was added. The walk had kept only the row's lowest two bits
(for the dithering pattern); it now keeps all ten.

The test I like best: one texture drawn into another, texel for pixel, unfiltered. Afterwards
the second texture's memory is the first's, word for word. That is the whole claim in one line.

## Mip levels, drawn by the rasteriser

A drawn texture needs its mip levels, and reading it back to the PC to compute them would cost
more than drawing it. The rasteriser can do it: `make_levels(texture)` draws each level from the
one before, as a square of half the size, textured with the larger level, filtered. Every pixel's
centre then lies exactly where four texels meet, all four weights are equal, and the bilinear
filter's result is their mean, (a + b + c + d + 2) >> 2 for each colour part. The test computes
exactly that in Python and compares every word of every level.

Two things it needed:

- **A level by name.** Normally the level is chosen by the texel's size on the screen. For this,
  the triangle must be drawn from one particular level: `r.mip(level=3)`. In the hardware nothing
  changed; without perspective the level is (the LOD base that the PC sends + 96) // 16, so the PC
  sends 16 × level − 96.
- **A flush between the levels.** The small levels share a block (the last five levels of any
  texture are 341 words). Drawing level 4 from level 3 needs level 3 as it is now, and the
  cache has the block from before. So the library flushes whenever the drawing leaves a
  surface in Morton order that was drawn into: by itself, in `target()`.

## The counters

Six read-only registers, all set to 0 by one new control bit:

| Counter | Counts |
| --- | --- |
| triangles | triangles started |
| pixels | pixels that the walk sent off (of a triangle, on the surface) |
| written | of those, the ones written to the memory; the rest failed the depth test |
| fetched | blocks of texture fetched |
| clocks | clocks in which the rasteriser was busy |
| cache clocks | of those, the clocks in which the cache was fetching or flushing |

Each event waits in a flip-flop of the register block before it is counted, so that the
counters hang on nothing that is short of time. The first four are exact, the model has them
too, and every hardware test compares them. The busy clocks are compared with the test bench's
own count of the `busy` signal, less one clock for each start (where `busy` is a clock ahead):
exact as well, on the first run.

`Raster.stats()` reads them; the demo prints them per frame when it ends.

## What the counters said, on the board

Things I could only quote from simulation before:

| | simulated | on the board |
| --- | --- | --- |
| A fetch of 64 words | about 77 clocks | 87.4 clocks nearest, 88.9 filtered (1.05 µs) |
| Flushing everything | 1025 clocks | 1025 clocks |
| Clearing the depth buffer | 1024 clocks | 1025 clocks busy |
| A plain pixel | 1.15 clocks | 1.117 (76,800 pixels in 85,755 clocks) |
| A textured pixel, blocks in the cache | 1.155 clocks | 1.123 (61,440 in 68,988) |
| A textured pixel, every block new | | 2.58 (61,440 in 158,411, 960 blocks) |

The fetch is slower on the board than in the simulation of the whole system; the display reads
its lines from the same memory. In the cold case 152,856 clocks are the warm drawing plus the
cache's waiting; the 5,555 left over are the pixels that were sent again after each miss, about
6 clocks a miss.

The demo, 900 frames:

| | fps | frames shown | pixels a frame | written | busy a frame | of the time | fetched a frame |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2 solids, floor | 59.6 | 900 | 57,996 | 80% | 0.82 ms | 4.9% | 0.3 |
| 3 solids, floor | 59.5 | 901 | 63,902 | 80% | 0.92 ms | 5.5% | 0.4 |
| 2 solids, `--live` | 59.5 | 900 | 64,534 | 82% | 1.36 ms | 8.1% | 311 |
| 3 solids, `--live` | 58.6 | 915 | 70,475 | 82% | 1.50 ms | 8.8% | 357 |

**The rasteriser is idle 95% of the time.** I had said the serial line was the limit; this is
the first measurement of how far. A frame of the demo is 0.8 ms of drawing in 16.7 ms.

`--live` is the new mode's demonstration: the first solid shows a picture that the FPGA draws
anew before every frame, into a 64×64 texture, a turning triangle on a shaded ground, with its
six smaller mip levels drawn after it. That is 15 more triangles and seven flushes a frame. Each
flush empties the whole cache, so everything the frame needs is fetched again: 311 blocks, 0.42
ms of waiting, a third of the busy time. Still 8% busy. With three solids it is the serial line
that gives out (33 triangles a frame): 15 frames of 900 were late.

## What went wrong on the way

- **A failed build that looked like a good one.** The first build with the counters missed the
  clock (82.19 MHz for 83.33). nextpnr writes its result all the same, `make` then found the
  file newer than its source, and the next `make bit` packed it into a bitstream without a
  word. I noticed because the log that I expected to say 90 MHz said 82. It was not loaded. The
  Makefile now has `.DELETE_ON_ERROR:`.
- **Timing got harder.** Eight seeds: 83.56, 76.85, 82.14, 84.50, 82.19, 86.29, 80.85, 90.19
  MHz. Four of eight meet 83.33, where the step before met it on all eight (85 to 97). The
  slowest paths are not in anything new: the SDRAM controller's refresh counter to its address
  pins (four seeds), the host FIFO's output to the bridge (two), and the cache's "is the block
  here?" to the start of a fetch (two). The first and the last are mostly wire (9 of 12 ns):
  68 block RAMs for the cache instead of 36 spread the design out. Following the user's standing rule, I did not go
  after it: the build uses seed 8 (90.19 MHz), and the default seed in the Makefile is now 8.
  One build without the counters reached 90.19 MHz on seed 5; with them seed 5 reaches 82.19.
  That is one pair of numbers and I do not read a cause into it.
- **Reading the counters made frames late.** My first version read them once a second. That is
  seven questions to the board, about 7 ms, in a frame that has 16.7. The demo with three
  solids went from 901 frames shown for 900 drawn to 909. Now every 17 seconds (the clock
  counter goes round after 51 seconds of drawing without a break).
- **`r.target(0)` after drawing into a texture** left the surface 64×64: `target` keeps the
  size when none is given. I wrote exactly that in the README example and then saw it; the demo
  had the same line. Both now give the size. It is a trap that is still there for others.
- **A test of mine drew nothing.** A 1024×1024 Morton surface with the depth test on: the
  depth buffer has 76,800 entries, pixels past its end fail the test, in the model and in the
  hardware alike. "0 writes, both agree" is a pass that says nothing; the test's own check on
  the number of writes caught it.
- **Small slips, each caught by its first run**: a loop variable named `row` hiding my new
  register (lint); a triangle of 120 pixels that I had counted as 136; eight textures at 2 texels
  a pixel fetch 8 blocks and not 32, because they are drawn from the 8×8 mip level, which is one
  block; the on-board check compared words in the gap between two textures that nobody had
  written.

## Checks

- `make check`: lint, 74 tests, 42 proofs.
- The hardware against the model, memory write for memory write and fetch for fetch, now also:
  random surfaces in Morton order in the any-parameters test; textures drawn, their mip levels
  drawn, drawn again after the cache had them; the largest Morton surface, with triangles
  where every bit of x and y has been 0 and 1.
- A mutation round, 67 small deliberate faults in the new code (registers, engine, cache,
  model, library): 61 caught at once. Three of the six survivors were gaps in the tests, now
  closed: exactly 1024 blocks are not "crowded"; drawing on the screen must not cause a flush;
  a level given by name is ignored in perspective. The other three change nothing that can be
  seen (counting `start` a clock earlier, for one).
- On the board: link test, memory test, 2D check, `raster.py check` with seeds 1, 2 and 3
  (eight Morton-order rounds among them, and each time the drawn textures: a 64×64 and a 32×32
  with all their mip levels, compared word for word with the model), the same on screen, the demo
  in four variants. No bytes dropped.

## What is not built

- **Flushing only part of the cache.** A flush empties all 1024 places when one texture
  changed. `--live` pays for that with 311 fetches a frame. The register write could carry an
  address range; places outside it would stay.
- **A cache with two places per block.** Measured, not built: see the table.
- **The timing.** Three known paths, each of which a register stage would shorten: in the
  SDRAM controller (noted since the 2D accelerator), after the host FIFO, and in the cache's
  miss. For the simplification round.
- **`target()` remembering the size** when it is not given.
- **Blending the drawn texture** (alpha, fog): the next step in the plan.

## Angles for a write-up

- "Measure the cache you are about to build": a 19-second script on the reference model
  answered the 2-way question before a line of hardware was written, and the answer was no.
- Round addresses are the worst addresses: how 0x40000 and 0x50000 lay two textures exactly
  over each other in a direct-mapped cache.
- Render-to-texture as one multiplexer, and mip levels as a filtered quad whose pixel centres
  sit where four texels meet.
- The counters' first finding: the rasteriser is idle 95% of the time.
- The build that failed timing and made a bitstream anyway.
