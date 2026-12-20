# Textures that are not square, and why the block stayed at 64 words

*2026-12-19 · Phase 6, part 10 · follows [trilinear filtering](2026-12-19-trilinear.md)*

A texture's width and height are now each a power of two up to 256, and need not be the same:
128×16, 4×64, 256×1. Such a texture takes as many words as it has texels, it has its smaller
copies like any other, and the rasteriser can draw into one.

![The demo with a 128×16 band at the back](2026-12-19-non-square-frieze.png)

Read back from the board's memory: the band of arrowheads behind the solids is one texture of
128×16 texels, shown one and a half times across the screen.

## The decision

The user's: *"okay lets do non square textures! imo to reduce padding waste on thin textures
we might need to drop block size to 8x4 or 4x4 - whatever makes more sense"*.

I did not make the block smaller, and said so before building, with the reason: with the
right order of texels in the memory there is no padding to save. That part is my call; the
user had left it open ("whatever makes more sense").

## Why there is no padding

A block is 64 words that follow each other in the memory. It is not an 8×8 piece of a picture:
it becomes one because of the order the texels are stored in (Morton order: the bits of u and
v in turn). So the question was not how large a block is, but what order a thin texture's
texels are in.

The bits of u and v can take turns only while both have bits left. In a texture that is wider
than high, they do for as many bits as the height has, and the width's other bits go above:

```
64 x 16:   [ 16x16 ][ 16x16 ][ 16x16 ][ 16x16 ]       a row of squares, each in Morton order
           words 0..255, 256..511, 512..767, 768..1023
```

A texture of w × h is then w × h words, whatever its shape, and 64 words in a row are a piece
that follows the picture's shape by itself:

| The texture's shorter side | 64 words are |
| --- | --- |
| 8 or more | 8 × 8 |
| 4 | 16 × 4 |
| 2 | 32 × 2 |
| 1 | 64 × 1 |

I checked that on the model before building anything on it: all 81 shapes from 1×1 to 256×256,
every word of every level used exactly once.

What is left of the padding: a texture as a whole is rounded up to a block, at most 63 words.
A 256×1 texture with its copies is 511 words in 512.

Smaller blocks would have cost more for each texel fetched. On the board a fetch of 64 words
takes 87 clocks, 23 of them for getting the memory started. A block of 16 words would be about
39 clocks: 2.4 a word against 1.4. And four times as many blocks to keep track of.

## What changed

**The size register.** `TEX_SIZE` was one logarithm and a bit for "has smaller copies". It is
now the width's logarithm (bits 3..0), the height's (bits 7..4), and the bit has moved to
bit 8. Everything that writes it goes through the library, which takes a size as one number
(a square, as before) or as (width, height).

**The smaller copies.** Each is half as wide and half as high as the one before, but not less
than one texel: 64×16, 32×8, 16×4, 8×2, 4×1, 2×1, 1×1. The last level is the longer side's
logarithm. The choice of level did not change at all (`rast_persp.sv` is untouched): it goes
by how many texels a pixel covers, and u and v are in texels.

**Where a level begins** used to be wiring: for a square texture, the sizes of the levels
before add up to a number with a 1 in every other bit. For other shapes it is still a pattern
of bits and no sum, because the levels' sizes are powers of two, each smaller than the one
before. The pattern depends only on the texture's shape; a level takes the bits of it above
its own size.

**A texel's place in its level** was wiring too, and is not any more: how many bits take turns
depends on the level, so each bit of a place is one of up to nine bits of u and v. That is the
one piece of real new logic. To keep it out of the way of the cache's timing, it is done a
stage earlier than the old wiring was, on u and v separately (a place is u's bits and v's bits
laid over each other, since they never want the same position), and stage 25 keeps the four
results. The stage that asks the cache then only picks two of four and has less to do than
before.

**A row or column of texels.** The cache is four memories, one for each value of an address's
lowest two bits, so that a pixel's four texels can be read in one clock: in Morton order those
two bits are the lowest of u and of v, and four neighbours are in four memories. In a level
that is one texel high there is no v, and the lowest two bits are both u's. The four texels
are then two, each twice. Two neighbours along u still differ in those two bits, so they are
still in two different memories; only which memory gives which texel had to be said in a more
general way (by the place's lowest two bits, and not by "u's bit and v's bit").

A second case turned up while I worked that out: the last level, one texel, can begin at an
address whose bit 1 is set. In a 2×1 texture, level 0 is words 0 and 1, and level 1 is word 2.
For a square texture a level never begins at such an address.

**Drawing into one.** A surface "in a texture's order" has the same rule: x and y take turns
for as many bits as the surface's shorter side has (its logarithm, rounded down, worked out
from the size register), and the rest follows. `Raster.target(texture)` and `make_levels` work
for any shape; where the copies are down to one row, each texel is the mean of two.

## What it costs

| | before (trilinear) | now |
| --- | --- | --- |
| Pipeline stages | 40 | 40 |
| Flip-flops | 12,300 | 12,405 |
| LUTs | 13,951 | 14,656 |
| Block RAM, of 208 | 150 | 150 |
| Multiplier blocks | 12 | 12 |
| Seeds that meet 83.33 MHz | 6 of 8 (79.5 to 91.8) | 6 of 8 (82.2 to 94.5) |

The pixels' queue is 8 bits wider (the level's width, height and how many bits take turns, in
place of one size); that fitted the block RAMs it had. The build's seed is still 7 (93.93 MHz).
The two seeds that fail do so on paths from before this step: the cache's miss and the SDRAM
controller's open row. (The first version, with the special case that the mutation round then
removed, had 12,406 flip-flops, 14,785 LUTs and 7 of 8 seeds, 74.8 to 93.3 MHz: two placements
of nearly the same circuit, and no reason to read anything into the difference.)

In time it costs nothing. The demo without the new band draws exactly the frame it drew before
this step: 57,997 pixels, 1.53 ms busy, 2.20 clocks a pixel.

| The demo, 900 frames each | triangles a frame | busy per frame | frames per second |
| --- | --- | --- | --- |
| With the band (default) | 11.8 | 1.74 ms, 10.4% | 59.5 |
| `--no-frieze` | 9.8 | 1.53 ms, 9.1% | 59.5 |
| `--solids 3` | 20.4 | 1.91 ms, 11.4% | 59.5 |
| `--live` | 11.8 and 15 for the live texture | 2.34 ms, 13.9% | 59.5 |

The band is 8,320 pixels and two triangles (258 bytes on the serial line).

## What went wrong on the way

The hardware matched the model on the first run again, in both builds; what failed were my own
tests.

- **A random triangle out of range.** My test for thin surfaces asked the tests' random
  triangle maker for one on a surface 1024 high; it adds a margin that goes beyond the 2047
  pixels a corner may be at.
- **Two thresholds.** I had put thin textures into the pool that the random tests draw from.
  Thin textures are few blocks, so tests that say "more than ten different blocks were fetched"
  fell short. I took most of them out of the pool again (the new test has every shape) and
  left the thresholds as they were.
- **A slow check script of my own**: the first layout check compared every block with every
  texel and did not finish in two minutes.

## What the mutation round found

92 small deliberate faults in the new hardware, model and library. 84 were caught. Of the
eight that were not, one changes nothing (a bit that is set either way). The other seven were
all in one place, and they were the interesting ones.

For a level that is a single row or column I had built a special case: which texel each of the
cache's four memories is asked for, and that only two of the four are asked at all. Seven
faults in it went unnoticed, including "never use the special case". That is not seven missing
tests. The special case was not needed:

- Each of the four memories supplies an address's lowest two bits itself and is told only the
  rest. Two neighbouring texels of a row have the same rest, and then it does not matter which
  of the two a memory is told, unless one ends in 11 and the other in 00.
- Those two are in memories 3 and 0, whose numbers differ in both bits. The ordinary rule
  chooses by one bit, and either bit tells them apart.

So the ordinary rule was right for single rows all along. I took the special case out (129
LUTs less), and what is left to say about a row of texels is a comment.

One of the seven did point at a real gap, though: nothing drew a thin texture between its
texels across the border between two blocks of 64 words with only the first block fetched. The
new test now does, along both sides of every shape, with the cache emptied before. Ten more
faults in the lines that replaced the special case: all caught.

## Checks

- The layout on the model: all 81 shapes, every level, every word once; where a level begins,
  as a sum and as the bit pattern the hardware uses; the blocks' shapes.
- The library's tests, where the expected places are said another way than the model says them
  ("a row of squares"): pixel for texel for nine shapes, filtered and not, in perspective and
  not; repeating across and down at different lengths, also from far out in the texture; half
  a texel off, the mean of four (of two, in a single row); every level of every shape by name;
  the level by size; a mix of two levels; the library's words and their smaller copies; a
  drawn texture and its copies for five shapes; surfaces in a texture's order of ten shapes.
- The rasteriser against the model, write for write and fetch for fetch: a new test with every
  shape up to the build's largest (58 of them on the larger build), each level drawn, the
  texture enlarged and repeated, a triangle through the levels, a mix of two; thin surfaces
  (1024×4, 2×1024, 512×1, 1×256); drawn textures of 32×8 and 2×16; shapes among the random
  tests. Both hardware builds.
- `make check`: lint, 82 tests, 42 proofs.
- On the board: link, memory and 2D checks; `raster.py check` with seeds 1, 2 and 3, where the
  textures are now of any shape and the surfaces in a texture's order of any two powers of two
  (128×32, 8×2 and 32×16 came up), with drawn textures of 64×16 and 4×32; the same on screen.

## What is not built

- **Sizes that are not powers of two.** Wrapping would need a division, or a rule that such
  textures do not repeat.
- **Textures larger than 256 a side.** u and v have 8 whole bits after the division.
- **A level per direction.** A 128×16 texture seen at an angle still takes its level from the
  direction that is squeezed most.

## Angles for a write-up

- "Make the blocks smaller" against "change the order": a block has no shape, the order gives
  it one.
- Morton order for rectangles: take turns while you can, then stop.
- Sums that are not sums: where a level begins, as a pattern of bits.
- The case that only a 2×1 texture has: a level that begins at an odd place.
- What stayed untouched: the choice of level, the cache, the queue's logic.
