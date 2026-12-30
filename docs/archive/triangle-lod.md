# Mip level selection entirely in the FPGA

*Note of 2026-12-30: with version 3 of the registers every triangle comes from the vertex buffer, and `RAST_PARAM`, `RAST_MODE` bit 11 and the formats `pc_setup` and `unindexed` are gone (`draw-calls.md`, step 2). The FPGA's LOD is the only one now; `sim/models/lod_study.py` was deleted the same day, since it runs only with the library of commit `7cab9b1`, where it can still be found.*

*2026-12-22. GEO-18. Study, design and what was built. Done, and on the board. The numbers of the study
are from `sim/models/lod_study.py`.*

## What it is about

Which mip level a pixel is drawn from (its LOD) is the log2 of how many texels a step of one pixel crosses. Until now
the PC worked out one number a triangle, the **triangle LOD**, and sent it as a word. The FPGA adjusts it for each
pixel's distance. Now triangle setup works the number out, and the PC only turns mip levels on.

What it gives:

- An index stream that is only indices (DEF-10). It no longer depends on the view, so a program can keep it.
- One word a triangle less to send, and no logarithm a triangle on the PC.
- Mip levels for the second texture need no second word. (They need a second unit: one does not have the time to run twice.)

## The arithmetic

In perspective the FPGA interpolates S = u * Q, T = v * Q and Q. A step in x crosses, in u,

    (S' * Q - S * Q') / Q**2        texels, with S' and Q' the gradients

The triangle LOD is counted from a fixed Q, which multiplies by Q**2 again. So Q**2 goes away:

    triangle LOD = log2 |N| + a constant        N = S' * Q - S * Q', at the triangle's middle

and with the three vertices, N needs no division either:

    3 * area * N = the sum over the three pairs of vertices (i, j) of   w_ij * (S_i * Q_j - S_j * Q_i)

`w_ij` is made of differences of the vertices' y (for a step in x) or x (for a step in y). There are four such N: u and v,
in x and in y. The larger of N_ux**2 + N_vx**2 and N_uy**2 + N_vy**2 counts, as today. Its log2 is the place of its first 1 with
the bits below it as the fraction, which is what the engine does for each pixel's Q. The area's log2 is
taken off.

## How many bits

S_i * Q_j and S_j * Q_i can be nearly the same, and little is left of them when one is taken from the other. So the two products are
made **in full**, 32 by 32 bits, each from four small multiplications. Only what is left is cut, to 17 bits below its first 1, which is
what one multiplier block of the ECP5 takes. Everything after that is done with 17 bits.

The difference from the PC's word, in sixteenths of a level (3,000 random triangles of each kind, 6,000 magnified ones, less those that
are below level 0 by both words; the mean, what 99 % are within, the worst):

| Way | No perspective | Perspective | Texture coordinates far from 0 | Thin triangles | Magnified | The corridor |
| --- | --- | --- | --- | --- | --- | --- |
| all cut to 12 bits | 0.44, 1, 49 | 0.43, 1, 8 | 0.89, 10, 39 | 0.49, 2, 27 | 30.24, 131, 184 | 0.36, 1, 1 |
| all cut to 17 bits | 0.40, 1, 8 | 0.41, 1, 1 | 0.42, 1, 4 | 0.41, 1, 2 | **2.12, 33, 95** | 0.36, 1, 1 |
| **products in full, then 17 bits** | 0.40, 1, 2 | 0.41, 1, 1 | 0.41, 1, 1 | 0.41, 1, 1 | 0.41, 1, 1 | 0.36, 1, 1 |

"Magnified" is the hard case: large texels, texture coordinates up to 2,000 texels from 0, and a distance that is up to 64 times
larger at one vertex than at another. With 17 bits all through, a triangle there can be six levels off. The first version
of the study did not show this: it left out every triangle that the PC's word puts below level 0, and so those that the
FPGA's word would have lifted above it.

The 0.4 that is left is from the simple log2 and from rounding to a whole word. Two sixteenths is the worst of all of them.

**The same texture coordinates at all three vertices.** N is 0 then, and the PC sends the lowest word there is: level 0. S and T are rounded,
though, so the difference is not quite 0. With 17 bits all through, 188 of 5,999 such triangles get a pixel from level 1 or a
smaller one. With the products in full, none. A difference of (Q_i + Q_j) / 2 or less can be all from that rounding, and is
taken for 0 in perspective; the word is then the lowest, as the PC's.

**In pictures** (corridor and demo) 0.6 to 2.4 % of the pixels change with the nearest mip level: the line where one level gives way to
the next moves a little. With trilinear filtering 3.6 to 7 % change, by one or two steps of a colour.

With u, v and Q in place of S, T and Q nothing is lost either, and there are fewer multiplications. But only an indexed triangle has u
and v; S, T and Q are in the parameter list for both formats. One way for both.

## In the hardware

`rtl/rast/rast_triangle_lod.sv`, a unit beside edge setup. The model's `triangle_lod_word` defines its word, bit for bit.

- **Two shared shifts, not twenty.** The study cut every number to 17 bits by itself. The unit finds one shift for the six differences
  of products (the largest gets 17 bits) and one for the four N. What a small one loses is small beside the largest, and only that counts.
- **A better log2.** The bits below the first 1 are up to 0.086 too low as a fraction. A table of 32 entries corrects that. The word is then
  the PC's own for about 97 % of 33,000 random triangles, magnified ones among them, and never more than 2/16 off.
- **114 clocks, always:** 54 for the twelve products in full (48 multiplications), 21 for the four N, 13 for the squares, the rest for
  shifts and logarithms. The shortest edge setup of a triangle that is drawn is 111 clocks, and attribute setup takes 40 more after it, so
  a triangle takes no clock longer. An assertion in `rast_regs.sv` watches that.
- **What it takes** (synthesis of the unit alone): one multiplier block, 1,221 LUTs and 178 carry cells, 759 flip-flops, 25 small LUT memories, no block RAM.
- **S, T and Q** are caught in two small memories as primitive assembly makes them, so the unit does not read the list. (Since 2026-12-30 with two halves each: the next triangle's come while this one's are read.)
- **The word** goes straight into place 61. The list's own way in is edge setup's at that time.
- **A triangle that is rejected or culled** stops the unit. Otherwise its word could overwrite the one of a `pc_setup` triangle after it.
- **Primitive assembly** does not wait for a word after an index any more, and is a clock shorter with texture.

## Decided

1. **LOD bias and a fixed level** get a register, `RAST_TEX_LOD` (+0x80): a signed bias in sixteenths of a level, and a bit that
   says the number is the level itself. As OpenGL's and Direct3D's LOD bias. The half level that rounds to the nearest mip
   level, which the library added unless filtering is trilinear, is added in the FPGA.
2. **`indexed` and `unindexed` triangles** no longer have the word. `pc_setup`, which is obsolete, keeps it. The version of
   the registers is 2, as for the change of the triangle formats: no bitstream is made between the two. The library drives version 2
   only; it had support for version 1 for a day, and the user dropped it.
3. **Mip levels for the second texture** are a step of their own, after this one: `second-texture-mip-levels.md`.

## On the board

15 of 16 placements meet 83.33 MHz, the best at 94.51 (seed 16, in SRAM and in the flash; 95.15 without the unit). The unit is among the 20 slowest
registers in few of them. Random triangles in all three formats, the corridor (nearest, trilinear, two textures in one pass) and the corridor
with a bias of 1.25 and -2 and fixed levels 2 and 1.5 are the model's picture, every pixel.

`scripts/bench_grid.py`, a grid with colours, texture, perspective and mip levels, before and after:

| Format | Bytes a triangle | Triangles a second |
| --- | --- | --- |
| `unindexed` | 73.1, now 71.1 | 3,858, now 3,998 |
| `indexed`, list | 20.6, now 18.6 | 13,206, now 15,478 |
| `indexed`, strips | 16.9, now 14.9 | 17,258, now 19,502 |

Without mip levels, and in the demo, nothing changes: the demo's 104 triangles a frame are few, and the FPGA is busy 3.27 ms as before.
