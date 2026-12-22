# Two textures on the board

*2026-12-22, on `main`. Step 6 of `docs/two-textures.md`, the last. TEX-02, TEX-34, TEX-35, ATT-10 and VTX-07 to VTX-10 are done.*

The question of the day before was whether light maps as in Quake 1 would fit. They do: 3 multipliers, no block RAM, one
clock a pixel, and the corridor lit in one pass.

## What the board draws

The corridor, 120 triangles over the whole screen, is the model's in every pixel. One pass takes 248,038 clocks, two take
431,592: 3.0 ms against 5.2. The design said about 247,000 before a line of it was written.

Against the picture in two passes no part of any pixel differs by more than one step, and 38 % of the pixels do by
one. That was predicted too: the first of two passes stores the walls with 16 bits.

Two frames after each other, with nothing flushed:

| Clocks (blocks fetched) | Two passes | One pass |
| --- | --- | --- |
| A first frame, cold cache | 432,707 (355) | 248,644 (355) |
| The next frame | 402,965 (56) | 221,997 (28) |
| trilinear filtering on the walls: first | 509,873 (420) | 328,876 (420) |
| next | 481,241 (102) | 295,628 (28) |
| the eye at 400: first | 392,343 (286) | 225,188 (287) |
| next | 366,253 (40) | 202,305 (26) |

In a moving picture nearly every frame is a "next" one. There one pass takes 55 to 61 % of the time of two. The number of
blocks is in every case what the model predicted.

![The four combine modes](2026-12-22-two-textures-four-ways.png)

Modulate, modulate 2x, add, add signed.

## Checks

- Seed 15 of the 16 placements, 95.15 MHz, loaded into SRAM. The flash still has an older design.
- `raster.py check`, random triangles with two textures among them, all four combine modes, in all four formats: 35 rounds each,
  none differs.
- The corridor in one pass and in two, plain and trilinear; and in one pass in each combine mode.
- The 2D accelerator's check, the serial link's test, the memory's self-test.

## Not done

A mix by the second texture's alpha (decals), mip levels for the second texture (detail seen from afar): places are kept for both.
