# A place on a whole sixteenth of a texel stays there

*2026-12-30. DEF-14 in `../gpu-spec.md`, found the same day (`2026-12-30-one-triangle-format.md`).*

## What was wrong

The FPGA works out where in the texture a pixel is in sixteenths of a texel. In perspective the place came out up to two sixteenths too small, where rounding down should cost one at most. Where the place should have been a whole number of sixteenths it was the one below on 98 of 100 pixels. That is so wherever a surface faces the viewer with a pixel, half a pixel or
a few pixels a texel: text, a picture on a wall. Such a surface, filtered, had a sixteenth of the texel beside in every pixel, and was not the same picture as without perspective. Without filtering nothing was to be seen.

## The first idea did not work

The proposal in the list of defects was a small constant, added before the quotient is cut to sixteenths, to make good the reciprocal's error. Measured over a million places before anything was built:

| Whole sixteenths that come out right, up to 256 texels | |
| --- | --- |
| as it was | 1.3% |
| with an eighth of a sixteenth added | 18% |
| with half of one added | 72% |
| S rounded and not cut, and half of one added | 99.9%, but that is another rule: half of all other places move by one, those without perspective too |
| **S four bits longer, and 6/32 of a sixteenth added** | **99.997%** |

The reciprocal is not what loses most. S is cut to 18 bits before the product, because that is what a multiplier block takes, and the lowest of these is worth half a sixteenth to a whole one.

## What it is now

- S and T keep 22 bits. The upper 18 go through the multiplier block as before. The lower 4 are multiplied by the upper 8 bits of the reciprocal in LUTs, beside it.
- The sum is made in 32nds of a sixteenth, with 6 of these added, in the clock that also shifts for the mip level. Still 20 clocks.
- The 6 are left out where the reciprocal is exact (Q a power of two). So everything without perspective is as it was, bit for bit.
- 6 and not more: the last pixel before a texel's border is 8/32 of a sixteenth from it at 32 pixels a texel, and must not be carried over.
- A colour in perspective has its own product with 18 bits (`rast_persp_color.sv`), which is finer than it needs. It has not changed, and has its own function in the model now, `colour_quotient`.

| | before | now |
| --- | --- | --- |
| any place, against the exact one, in sixteenths | -2.04 to 0.08, mean -0.86 | -0.98 to 0.27, mean -0.35 |
| whole sixteenths right, up to 256 texels from 0 | 1.3% | 99.997% |
| 256 to 512 | 3.7% | 98.8% |
| 512 to 1,024 | 7.4% | 88% |
| 1,024 to 2,048 | 15% | 72% |

Far from 0 it is the reciprocal's 16 bits that count: one part in 32768 of 1,024 texels is half a sixteenth. Nothing is more than one sixteenth off there either. It can be had by a longer reciprocal, if something ever needs it.

**How far it can be enlarged.** A facing surface is exactly what it is without perspective up to 32 pixels a texel, filtered or not, in all of a texture of 256. At 64 it is not: the places are finer there than the 32nds of the sum. Without filtering 3% of the pixels have the texel beside theirs (5% before), and with it about 36% differ by a sixteenth (55% before). A
place can also come out too large now, by 6/32 of a sixteenth at most, which it never did before.

Drawn by the model with real triangle setup, at random distances: of 392,000 filtered pixels with 1, 2, 4 and 8 pixels a texel, 97 to 99 of 100 differed from the same surface without perspective, and none does now.

## How it is tested

- A facing surface at any distance has the places that it has without perspective, exactly, with up to 8 pixels a texel and textures up to 256. The tests that draw a texture a pixel a texel, repeated and enlarged use distances of all kinds now, and not only powers of two.
- The quotient is less than a sixteenth below the exact one and at most 6/32 above, for any Q; whole sixteenths by the count above.
- Six of the model's tests fail with the old arithmetic. The hardware is held to the model by its own test and the rasteriser's.
- Seven deliberate faults in the unit, all found: another constant, the constant where it should be left out, a bit of the lower four lost, S's and T's mixed up.

## Size and timing

161 LUTs and 158 flip-flops more (19,271 and 19,261 as synthesised), no multiplier block. Placements of 16 that meet 83.33 MHz: 12 with the standard tools (15 before) and 15 with the fast ones (11 before). None of those that fail does so here. `2026-12-30-fog-in-two-products.md` goes on with that.

## On the board

Together with the fog's change, seed 10, standard tools.

- **120 filtered textures that face the viewer at random distances,** 1 to 8 pixels a texel, each against the same one without perspective: with the bitstream before, 372,998 of 380,928 pixels differed. Now none does.
- All 73 pictures of the eight workloads are the model's in every pixel, and so are 16 rounds of random triangles and the corridor in one pass and in two. The model's pictures were made anew: 13% of the pixels of the Quake level changed, 6% of the terrain's, 2% of the boxes', by one or two of 63 steps and four at most. The knot has no texture and is as it was.
- A frame takes as long as before.

## For a write-up

A defect with a plausible cause and a one-line remedy written beside it. A script of forty lines showed that the remedy would have mended a fifth of it. The loss was one step earlier than where it was seen.
