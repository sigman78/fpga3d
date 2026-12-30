# Mip levels for the second texture: design

*Note of 2026-12-30: with version 3 of the registers every triangle comes from the vertex buffer, and `RAST_PARAM`, `RAST_MODE` bit 11 and the formats `pc_setup` and `unindexed` are gone (`draw-calls.md`, step 2). What the text says of them no longer matters.*

*2026-12-22. TEX-36. Built, and on the board. Pictures and blocks are from the reference model
(`sim/models/lod2_study.py`). What is marked "estimate" was read off the code before it was built; what came of it is at the end.*

## What it is for

A light map is drawn large, a texel over many pixels, and needs no mip levels. A **detail texture** is the opposite: fine grain,
repeated many times over a wall, so that the wall does not blur when it is near. Nearly everywhere else it is drawn small.

![A detail texture without mip levels, and with them](../hist/2026-12-22-second-texture-levels.png)

The corridor with a detail texture of 64x64, four of its texels to one of the wall's, combined by "add signed". Left as the FPGA draws it
now, right with mip levels and trilinear filtering. Without them a detail texture is noise.

| Second texture | Texels to one of the wall's | Its levels | Clocks a pixel, about | Blocks fetched | Sparkle |
| --- | --- | --- | --- | --- | --- |
| 64x64 | 4 | none | 2.2 | 222 | 8.9 |
| | | nearest | 2.2 | 172 | 1.2 |
| | | trilinear | 3.2 | 180 | 1.2 |
| 64x64 | 1 | none | 2.2 | 222 | 7.6 |
| | | nearest | 2.3 | 238 | 3.3 |
| | | trilinear | 3.3 | 244 | 3.2 |
| 256x256 | 4 | none | **31** | **27,461** | 8.9 |
| | | nearest | 2.3 | 270 | 1.2 |
| | | trilinear | 3.4 | 365 | 1.2 |

The wall itself has the nearest level here; with trilinear filtering on the wall too, each row is about one clock more. "Sparkle" is how much a pixel's green (0 to 63)
changes when the eye goes one unit forward. A part of it is only the picture moving.

- **The gain is the picture.** For a texture of 64x64 the cache gains little: it is 64 blocks and fits its half of 512.
- **For a large texture it is speed too.** 256x256 is 1,024 blocks. Drawn small without levels, about every third pixel fetches one.

## What a program sees

| Register | Bits | |
| --- | --- | --- |
| `RAST_TEX2_SIZE` +0x7C | 8 | The second texture has its mip levels, as bit 8 of `RAST_TEX_SIZE`. Counts only with mip levels on (`RAST_MODE` bit 7) |
| | 17 | Trilinear filtering of the second texture. Bit 16 stays free for more combine modes |
| `RAST_TEX_LOD` +0x80 | 27:16 | The second texture's LOD bias, as 11:0 for the first |
| | 28 | Those are a fixed level, as bit 12 |
| `RAST_CAPS` +0x68 | 10 | The design has all this |

- **The version stays 2.** All these bits are "not kept, reads 0" now, and with them at 0 every triangle is drawn as today, in as many clocks.
- **Settings of its own,** as for bilinear filtering: a wall with trilinear filtering under a detail texture without is a likely wish, for the clock it saves.
- **No format changes.** Not a word more in a vertex, a list or the index stream.
- **`pc_setup`** gets level 0 for the second texture, as now, or a fixed level. A second LOD word in a format that is obsolete is not worth its place.

In the library: `Raster.texture2` takes a texture's levels as `texture` does, and gets `trilinear=`; `Raster.mip` gets the second's bias and fixed level.

## In the hardware

### The second triangle LOD

Its arithmetic is the first's, with S2 and T2 in the place of S and T. **The unit cannot simply run twice,** as `triangle-lod.md`
supposed. It takes 114 clocks, twice 228. For the triangle with the shortest setup there are 163: 111 for edge setup and 52 for attribute setup with
two textures. More often there are about 206.

| Way | Clocks a triangle | Costs (the unit: from its synthesis; the rest: estimates) |
| --- | --- | --- |
| **A second unit beside the first** | none more | 1 multiplier (37 of 156), 1,221 LUTs, 759 flip-flops |
| One unit twice, and the drawing waits for it | up to 65 more | the waiting, and a choice at its inputs |
| One unit, the two woven into each other | about 190 in all: up to about 30 more | a harder state machine |

| No second LOD: the first one's and an offset that the program gives | none more | an adder. Right only if u2, v2 are a scaled copy of u, v |

**The last way is exact for what this is for.** A detail texture has the wall's coordinates times a number, and its LOD is then the
wall's plus 16 * log2 of that number. In the corridor, with 1 and with 4, every pixel is the same as with a LOD of its own. It is wrong as soon as the
two are not copies of each other: with v2 = 8 v and u2 = u, 81 % of the pixels differ, 24 % by more than 2 of 31. A reflection or a glow with
coordinates of its own is such a case. And the program has to know the number.

**Proposed: the second unit,** because it has no such rule, and 1,200 LUTs are there. The chip is 30 % full. No new control, no wait, and the same module with another place to listen at. It adds half a level unless the second texture's own trilinear bit is set. Its word goes to a register
beside the list and not into it: the list has no place left for it but at its end. A `pc_setup` triangle sets that register to the lowest LOD.

### The engine

- **The level:** the second texture's visit takes its own triangle LOD, last level and fixed bit. That is a choice more in front of the division, where
  S or S2 is chosen today.
- **Where a level begins:** today that is 0 for the second texture. It gets the first one's pattern for its own size. The two patterns only depend
  on the registers, so each can be worked out in a register ahead, and that path gets shorter than it is.
- **Trilinear filtering:** one visit more, `up` with `second`. The order is: the wall's, the wall's next level, the second's, the second's next level. The register
  that keeps the first of two levels is free again by then.
- **Two visits can end in one clock then,** which cannot happen today and is an assertion in `rast_engine.sv`: the wall's last at stage 33 and the second's first behind it at stage 32. The count of what
  is on its way has to take off two. If it does not, the walk stops for ever after 64 such pixels.
- **The queue, the filter, the cache** stay as they are. The level and the fraction already go with each visit.

A pixel takes one clock for each texture and level: 2 to 4.

### The risks

- **Timing** where the LOD enters the division, and the cache's address. 15 of 16 placements meet the clock today, 81.7 to 94.5 MHz.
- **Timing in the unit itself.** The slowest path of 2 of those 16 placements began or ended in it (87.0 and 87.7 MHz). A second one is a second chance for that.
- **The count of visits:** the one place where an error hangs the board and not only the picture. It gets a deliberate fault of its own.

## Nearest level or trilinear

![The nearest level left, trilinear right](../hist/2026-12-22-second-texture-nearest-trilinear.png)

Coarse grain, one of its texels to one of the wall's, the worst case. Left the nearest level: lines on the walls and the floor where a level begins. Right
trilinear. With finer grain the lines are hard to see. The table does not show this: sparkle is the same with both. The picture is the only
argument, against one clock more a pixel and the risk in the count of visits.

## Decided

1. **The second LOD comes from a second unit,** not from the first LOD and an offset.
2. **The second texture gets trilinear filtering as the first has it,** with a bit of its own.
3. **`pc_setup` has no levels for the second texture.**

## The order of the work

1. This design. Done.
2. The reference model and the library, with the registers above. Done.
3. The second unit and the level for the second visit, against the model. Done.
4. Trilinear filtering for the second visit. Done together with 3: the random tests write both bits.
5. Done: 16 placements, then the board: the pictures above against the model, and the corridor with light maps, which must take as many clocks as before.

## On the board

14 of 16 placements meet 83.33 MHz, 81.1 to 92.8 (seed 3, in SRAM). It took 1,295 LUTs, 850 flip-flops and one multiplier more.

The corridor with a detail texture, sixteen ways (both sizes; no levels, nearest, trilinear; LOD bias and fixed level on either texture; all three formats),
and random triangles in all three formats are the model's picture, every pixel. The clocks here have everything in them, setup and rows too:

| Second texture, 4 texels to one | Its levels | Clocks a pixel | Blocks fetched |
| --- | --- | --- | --- |
| 64x64 | none | 3.09 | 222 |
| | nearest | 3.02 | 172 |
| | trilinear | 4.02 | 180 |
| 256x256 | none | **36.8** | **27,461** |
| | nearest | 3.17 | 270 |
| | trilinear | 4.25 | 365 |

The corridor with light maps takes as long as before: 247 to 250 thousand clocks in one pass, 247 before. (The same picture differs by about 1 % from
one time to the next; in the simulation, where nothing else uses the memory, every count without the new settings is the same to the clock.) Triangles a second are the same too.

**The first round of placements failed,** 3 of 16. The slow path was not in anything new. It went from the texture cache's `busy` through the memory's `ready` to the
FIFO that the blender's writes come from. A write does not wait for that `busy`, and synthesis had found this out by itself until now, and this time not.
`rast_blend` now has a `ready` for reads and one for writes. The unit's own path, the risk named above, is in the slowest of one placement (90.4 MHz).
