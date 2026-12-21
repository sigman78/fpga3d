# Mip levels: the right level of the texture for every pixel, from a count the divider already had

*2026-12-19 · Phase 6, part 4 · follows [perspective](2026-12-19-perspective.md)*

The floor under the crate slides towards the viewer now, and its far end is calm. With
`--no-mip` the same far end crawls: every pixel there covers several texels, shows the one its
centre happens to hit, and hits another one in the next frame.

| Mip levels, floor one level sharper (the demo) | Mip levels, by the rule | None |
| --- | --- | --- |
| ![with](2026-12-19-mip-levels-with.png) | ![rule](2026-12-19-mip-levels-rule.png) | ![without](2026-12-19-mip-levels-without.png) |

(The reference model's pictures, as in the entry before: the board draws the same words.)

A still picture shows only half of it; the other half is what happens between frames. Measured
on the model, floor alone, sliding 0.02 units a frame: how much a pixel's green changes from
one frame to the next, on average, of 255.

| Rows of the screen | No mip levels | By the rule | Half a level sharper | One level sharper |
| --- | --- | --- | --- | --- |
| 150 to 164 (far) | 6.0 | 1.4 | 1.7 | 1.9 |
| 165 to 189 | 5.4 | 2.6 | 3.1 | 3.9 |
| 200 to 239 (near) | 5.8 | 5.0 | 5.8 | 5.8 |

Near the eye the tiles are larger than pixels and a moving joint changes pixels honestly; far
away most of the change without mip levels is noise.

## The decision

The user's, after the perspective step: "go ahead with mip levels, and later we will deal with
the serial speed". The order had been set one step earlier (perspective, mip levels, serial
line, texture cache), with the reason that the first two change what is drawn and the cache
must not.

## What a level is, and where it is kept

Level 0 is the texture. Level 1 is half as wide and half as high, each texel the mean of four
of level 0; and so on down to one texel. The PC makes them (`with_levels` in
`sw/host/raster.py`; means are taken with fractions and rounded for each level by itself, so
the rounding to 16-bit colours does not pile up from level to level). In the SDRAM they
follow the texture, a third more words. Bit 4 of `TEX_LOAD` tells the loader to go on reading
after the texture: 4^n words, then 4^(n-1), ... then 1.

In the store, **every size of picture has its own place, whichever texture it belongs to**.
The picture of 64 x 64 is in the same place whether it is level 0 of a 64 texture or level 2 of
a 256 one. So one number says where to look, the picture's size, and it is "the texture's size
less the level".

The store was four memories (even and odd u and v, so that the four texels a filtered pixel
needs can be read at once), 16 block RAMs each for the largest texture. A quarter of each
picture goes into each memory, so there the places are 16384 words, 4096, 1024, ... 4, 1, and
one more word for the single texel: 21,846 words, 22 block RAMs, where an obvious layout (a
power of two per level) would take 32. They lie one after the other, largest first, and the
offsets 16384, 16384 + 4096, 16384 + 4096 + 1024 are in binary 1 00.., 1 01 00.., 1 01 01 00..:
a row of `01` pairs. With the texel's place within its picture written with u's and v's bits
in turn (v6 u6 v5 u5 ...), a picture's bits end exactly where its offset's pairs begin, and the
address is, for each pair of bits, either `01` or a bit of v and a bit of u. No addition, no
shift by a variable amount: a choice per pair, by the picture's size.

    size 256   0 vu vu vu vu vu vu vu       16384 words from 0
    size 128   1 00 vu vu vu vu vu vu        4096 words from 16384
    size  64   1 01 00 vu vu vu vu vu        1024 words from 20480
    ...
    size   1   1 01 01 01 01 01 01 01        the word at 21845

88 block RAMs in all, 24 more than before; with the depth buffer's 75 the chip is at 166 of
208.

## Which level: the count of leading zeros, twice

The level for a pixel is the log2 of how many texels a step of one pixel covers.

The plan, written a step ago, said the hardware part of that would be "log2 of the distance",
from the count of Q's leading zeros that the division makes anyway. Working it out gave
**twice** that. With u = S / Q, how u changes from a pixel to the next is

    (gradient of S - u * gradient of Q) / Q

and on a surface seen at an angle u itself goes with 1/Q, so the whole goes with 1/Q^2. In
words: twice as far away, a surface is half as large on the screen, and it is also seen at a
flatter angle, which squeezes it by two once more in the direction that runs away from the
eye. Across the screen (along a line of equal distance) it is only 1/Q. The level has to go by
the larger of the two, or the squeezed direction sparkles, and for a flat surface the larger
one is always the one with 1/Q^2. What is left over, the number in front of 1/Q^2, changes
slowly across a surface (it grows by the length of the line of sight, 1 at the middle of the
view to 1.4 at the edge of a 90 degree view).

So:

    level = (the triangle's LOD base, from the PC)  -  2 * log2(Q)

in sixteenths of a level:

    lod = base + 32 * n - f        n: Q's leading zeros; f: the 5 bits below Q's first 1

Q is m * 2^(31 - n) with m between 1 and 2, and log2(m) is taken as m - 1: right at both ends,
0.086 too small in the middle. That makes a level begin up to a sixth of a level early, which
I left: the library takes half of it off the triangle's LOD base, so that the error is the same
size both ways.

In `rast_persp` this is three registers' worth of small sums in the clocks where the reciprocal
is being divided out, a wait, and at the end u and v shifted right by the level: they then count
in that level's texels, and everything after (the half texel for filtering, the wrap at the
picture's size, the four texels, the bilinear filter) works as before, with the level's size in
place of the texture's.

**The triangle's LOD base** (`mip_base` in `raster.py`) is the exact level at the triangle's
middle, from the same planes that give the gradients. What that leaves, measured for each pixel of
three test floors that fill a 90 degree view from near the eye to far off: the hardware's
level is 0.48 below to 0.27 above the exact one. Off-centre the texture runs at a slant on the
screen, which the one LOD base per triangle does not follow.

## One level for two directions

By the rule, the demo's floor loses the joints that run away from the eye a good way before
the horizon (middle picture). That is not a bug in the choice of level; it is what one level
for both directions costs. Far away a pixel covers many texels front to back and few side to
side, the level goes by the many, and the side to side detail is averaged away with it. A
level sharper gives most of it back and the far rows still change by 1.9 and not 6.0. The
library takes a bias (`Raster.mip(bias=...)`), the demo's floor uses -1 (`--floor-bias 0` for
the rule), and the hardware knows nothing of it: the bias is in the triangle's LOD base.

## What the checks found

- **The old tests first.** With the model changed and no new test written, 24 of the 26 model
  tests passed; the two that did not were about what had changed (the list's length, and a
  test that looked into the model's store). The same on the hardware: the store rebuilt with
  another layout, the loader rewritten, two more stages, and all 17 rasteriser tests passed
  before any of them knew about levels.
- **The hardware matched the model on the first run** with levels as well: 18 tests on a store
  for 128 x 128 and four of them again on one for 32 x 32.
- **A unit test that was stricter than the rasteriser.** The level's two numbers for the
  triangle (the LOD base, `base`, and the last level there is) never change while a triangle is
  drawn. The test of `rast_persp` changes them with every pixel all the same, and failed: the
  module read them three and four clocks after the pixel went in, so each pixel got its
  successor's. It now carries both along with the pixel (64 flip-flops) so that what comes out
  belongs to what went in, whatever the surroundings do.
- **Tests' own mistakes**, three: a quad that asked for 8000 texels in perspective, which the
  library rightly refuses above 2048; a count of checked pixels set higher than the floor had;
  and twice a wrong idea of which levels a random run would get to see.
- **Random pictures as mip levels.** In the tests that say exactly what must come out, the
  levels are not reductions of the texture but unrelated random pictures: a texel from the
  wrong level or the wrong place cannot pass for the right one. "A texture drawn at half its
  size is, pixel for pixel, its level 1" is the exact test, the twin of "a texture drawn at
  its own size is itself". Where the test is about which level, every texel of level k is the
  number k + 1.
- **`make check`**: lint of 41 modules, 59 tests, 39 proofs, all passing. None of the proofs
  is new: the level is three additions and a comparison with nothing to prove but that they
  are the model's, which the tests say for 30,000 random pixels and for every border between
  two levels.
- **81 deliberate mistakes**, one at a time, each against the tests that should notice: 61 in
  the model and the hardware (a wrong bit of the level's formula, a level's place in the store
  off by one pair, the loader's count of words, the parameter list's order) and 20 in the
  library. 76 caught at once. Three more made the hardware's parameter list a different length
  from the model's, after which the simulation waits for a triangle that never finishes and
  runs into the 7 minute limit; run against the register test alone, each fails in under
  14 microseconds of simulated time. Two survived, both at the ends of the library's
  `mip_base`:
  - *A triangle with one texel all over* has no level to work out, and the function returns
    the lowest word there is. Returning 0 instead passed every test. Writing the test found
    more than the gap: in perspective the function did not get to that line at all. It
    compared two floating-point numbers that should be equal (how S changes, and how it would
    change by Q alone) and what was left of them, 2^-55 of a texel, went on as the texel count.
    The word came out as -884, which is still level 0 everywhere, so no picture was ever
    wrong, but by luck. The gradients are worked out in fractions now, and the difference is 0.
  - *The word's two ends.* The function stops at -32768 and 32767; without that it passed too.
    The triangle's own numbers cannot get there (a few hundred either way at most), but the
    bias is the caller's and can. Tested with a bias of 5000 levels both ways.

## Timing: the predicted risk, somewhere else

The plan had "80% of the block RAM, so timing is the risk". It was, but not in anything this
step added.

Eight placements (seeds 1 to 8; the build uses 5), MHz, 83.3 needed:

| | Seeds 1 to 8 | Meet 83.3 |
| --- | --- | --- |
| Before (perspective) | 96.7 95.2 89.1 93.1 89.9 92.0 94.5 94.9 | 8 of 8 |
| With levels, first build | 83.2 87.4 85.3 82.3 87.6 86.3 85.8 85.7 | 6 of 8 |
| With a register in the loader | 86.4 80.0 83.2 92.7 90.5 86.1 84.1 84.3 | 6 of 8 |

In the first build the slowest path of the default seed, and of two more, was new: from the
memory arbiter's "here is an answer" to the texture loader's counters, which had grown (which
picture, which row, the end of a picture). That one was mine to fix, with a register on the
answer in the loader, which nothing notices but the path. The other five seeds had their
slowest path in the SDRAM controller, from its refresh counter or the request's address to the
registers at the address pins, where this step changed nothing.

After the fix no seed's slowest path is in the loader, the build's own seed went from 87.6 to
90.5, and it is still 6 of 8, with two other seeds missing. The slowest paths are now: display
fetch to the arbiter's tag memory (four seeds), the SDRAM controller (two), the 2D accelerator
(the build's seed: 2.2 ns of logic and 8.9 ns of wires), and once a texture block RAM's output
to the register behind it. All but the last are old, all are mostly wire, and every seed is 5
to 10 MHz below where it was. 24 more block RAMs, in columns that are now four fifths full,
push everything else apart.

I stopped there. The bitstream on the board meets its timing with 7 MHz to spare, and the next
candidates (the SDRAM controller's "is a refresh due?" as a flip-flop of its own, for one) are
changes to parts that this step has no business in. But the margin that perspective left is
gone, and the next thing that adds block RAM will not fit as easily. The texture cache, when
it comes, replaces the 88 block RAMs of this store with something smaller.

Resources: 12,282 flip-flops (11,436 before), 13,136 logic cells (12,575), 166 block RAMs
(142), 8 multiplier blocks.

## On the board

`raster.py check` passes with levels in the mix: random textures with random words where their
mip levels would be, loaded with and without them, with a bias now and then, triangles
with up to 1500 texels across. 24 rounds over three seeds.

**How long a load takes** was a number the library only guessed: four clocks a word, in its
estimate of how busy the FPGA is. Measured, 20 loads of 256 x 256 in a row take 18.0 ms, and
23.0 ms with the mip levels: 1.1 clocks a word. I measured it because the demo had become
slower and the estimate looked like a suspect (too much estimated work makes the library stop
and ask the board whether it has caught up). It was not the reason; the estimate is 2 clocks a
word now anyway.

**The demo is slower, and the reason is two bytes.** Two solids and the floor: 45.4 frames a
second, from 49.1; with `--no-mip`, on the same bitstream, 49.1 still. The triangle's LOD base
is one more 16-bit word in each triangle's list. Counted on the serial port for
300 frames:

| | Bytes a frame, mean | Most | Frames above 1600 bytes |
| --- | --- | --- | --- |
| With levels | 1332 | 1638 | 89 |
| Without | 1307 | 1614 | 62 |

The line carries about 1600 bytes in a sixtieth of a second, and a frame that needs more takes
two. 25 bytes more on average moved 27 frames of 300 over that edge. One solid with the
floor, or two without it, are at 59.6 as before. The serial line is next on the plan.

Loading three textures with their mip levels in every frame works out to 0.2 ms, and is not what
costs.

**"Visibly slowing down time to time."** The user saw it before I had put the two numbers
together: the demo does not run evenly, is that the serial speed? Measured frame by frame, 900
frames: 729 frames of under 1500 bytes each take one refresh of the screen, 169 frames of 1540
to 1700 bytes each take two, none takes more. The two-refresh frames come in runs, nine of
them, the longest 51 frames: as the solids turn, more of their faces come into view, the frame
grows past what the line carries in a sixtieth of a second, and for up to 1.7 seconds the
picture is at 30 frames a second. And the demo moved everything by a fixed step per frame
drawn, so at 30 frames a second everything also moved at half speed, which is what makes it so
visible. The motion goes by the clock now (`tick` in `demo`): a slow frame is a longer step,
not a slower world. The frames are still dropped; that is the serial line's to fix.

## Smaller things

- **The floor moves** in the demo now (`slide` in `draw_floor`). On a floor that stands still
  nothing sparkles, with or without levels: the pattern is wrong in the same way in every
  frame.
- **The diagram's stage numbers were one off** in the perspective step: I had numbered the
  divider's stages by its own clocks, which start one before the engine's stage 1. Corrected
  with this step's changes (`docs/diagrams/raster.svg`).
- **33 stages**, from 31: one for the shift by the level, one in the store to work out the
  four addresses before the memories are asked. 1.152 clocks a pixel (3391 clocks for 2944
  pixels), from 1.150.

## What is not built

- **Trilinear filtering.** Where the level changes there is a line on
  the floor, faint but there, where the picture gets softer in one step. The fraction of the
  level is there (the lowest 4 bits of `lod`); what it would take is eight texels a pixel and
  not four: a second store, or two reads.
- **A level for each direction** (anisotropic filtering), the real cure for the floor's blur.
- **The exact level per pixel**, from how u and v differ between neighbouring pixels. It
  needs neighbours; the walk has one pixel at a time.
- **Coplanar triangles that agree.** Each triangle's LOD base is right at its own middle, so two
  triangles of one flat surface can differ by a little, and the line where the level changes
  then has a small step where they meet. The demo's floor happens to be symmetric and has
  none. An LOD base worked out for the surface and not the triangle would cure it.
- **Two textures in the store.** Levels are kept by size, so two textures cannot be there
  together. The cache will have to change that, and is the place for it.

## Angles for a write-up

- "Twice the leading zeros": a mip level without a logarithm, a derivative or a neighbouring
  pixel, and why it is twice.
- An address that is wiring: laying a pyramid out so that its offsets and its texels' bits
  never meet.
- Two bytes that cost four frames a second: a threshold, counted.
- The test that was stricter than the system it tests, and why the module was changed and not
  the test.
- One level, two directions: what MIP mapping blurs, shown with one number moved.
