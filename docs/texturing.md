# Texturing

How a pixel gets its colour from one or two textures. `sim/models/raster_model.py` defines the result bit for bit; the hardware is `rtl/rast/rast_engine.sv`, `rast_persp.sv` and
`rast_cache.sv`. The colour's further way is in [colour-and-alpha.md](colour-and-alpha.md), the registers in [command-stream.md](command-stream.md), the capabilities in
[gpu-spec.md](gpu-spec.md) (TEX-...).

There is one texture unit. In a clock it gives the four texels around one place in one mip level: a **visit**. A pixel makes one to four visits, and none if it fails the depth
test, which comes first.

## A texture in the memory

- **Size:** 1 to 256 texels wide and high, each a power of two, not only square (`RAST_TEX_SIZE` bits 3:0 and 7:4, the logarithms).
- **Address:** any multiple of 64 words in the SDRAM (`RAST_TEX_BASE`). A texel is a 16-bit word.
- **Format** (`RAST_TEX_SIZE` bits 10:9):

| Bits | Format | Bit 15 ... bit 0 | Alpha | For |
| --- | --- | --- | --- | --- |
| 0 | RGB565 | 5 red, 6 green, 5 blue | none, counts as 255 | opaque textures |
| 1 | ARGB1555 | 1 alpha, 5 red, 5 green, 5 blue | 0 or 255 | cut-outs |
| 2, 3 | ARGB4444 | 4 alpha, 4 red, 4 green, 4 blue | 16 steps: 0, 17, 34 ... 255 | soft edges, partly translucent things |

Each part is widened to 8 bits by repeating its upper bits below, so the largest value is 255. Stage 30 does it, not the next one: in front of the filter's arithmetic the choice of
the format is a slow path.

**Morton order.** The bits of a texel's place are those of u and v in turn, u's lowest bit lowest. So 64 words are a square of 8 x 8 texels, which nearby pixels need too. If the
texture is not square, u and v take turns for as many bits as the shorter side has, and the longer side's other bits follow above: a row or a column of squares. No word is left
empty. 64 words are 16 x 4 texels where a texture is 4 high, and 64 x 1 in a single row.

**Mip chain** (`RAST_TEX_SIZE` bit 8). The smaller levels follow the texture directly, each half as wide and half as high but never less than 1, down to one texel: 64x16, 32x8,
16x4, 8x2, 4x1, 2x1, 1x1. Each is in Morton order. A chain takes a third more room: 1,366 blocks of 64 words for 256x256. Where a level begins needs no adder: the sizes before it
are different powers of two, so their sum is a pattern of bits that only the texture's shape decides.

`texture_words` in `sw/host/raster.py` makes the levels on the PC. A texel is the mean of those it covers, its colour weighted by their alpha. In ARGB1555 it is opaque if at least
half of them are, so thin parts of a cut-out disappear from the small levels.

## Which texel: the division

On the screen u/w, v/w and 1/w change evenly, and u and v do not. So S, T and Q are interpolated, and each pixel divides (`RAST_MODE` bit 6):

    u = 4096 * S / Q,   v = 4096 * T / Q          texels

Without perspective Q is 2^28 for every pixel: u is then S as a 16.16 number, and the division is exact. There is one path for both. `rast_persp.sv` takes a pixel every clock and
20 clocks for each:

    n   = leading zeros of Q (at most 31)
    r   = 2^31 / (upper 16 bits of Q << n), rounded down          32768 .. 65536, from rast_recip.sv
    s   = bits 32..15 of S << n (signed, 18 bits),   low = the 4 bits below
    u   = ((s * r >> 11) + (low * (r >> 9) >> 6) + (6, or 0 if r is 65536)) >> 5          sixteenths of a texel

- **18 bits and 4 more:** a multiplier block takes 18. The lowest of these is worth half a sixteenth of a texel to a whole one, which is too coarse. The 4 bits below are multiplied
  in LUTs.
- **The 6** is 6/32 of a sixteenth. It makes good what the cuts take, so that a whole number of sixteenths stays one. It must not be larger: at 32 pixels a texel the last pixel
  before the next sixteenth is only 8/32 away from it. Where r is 65536 (Q a power of two) nothing is lost, and nothing is added.

How far the result is from the exact quotient, in sixteenths of a texel. It is rounded down, so 0 to -1 is perfect (the model, 2026-12-30):

| Distance from 0, in texels | Any place is off by | Whole sixteenths that come out right |
| --- | --- | --- |
| up to 256 | -0.97 to 0.25 | 99.99% |
| 256 to 512 | -1.05 to 0.36 | 99% |
| 512 to 1,024 | -1.25 to 0.58 | 88% |
| 1,024 to 2,048 | -1.7 to 1.0 | 72% |

Farther out r's 16 bits are the limit: one part in 32768. Within 256 texels of 0 and up to about 32 pixels a texel, a surface that faces the viewer looks the same as without
perspective.

**Range.** In perspective u and v must be below 4,096 texels either way, or S does not fit its 32 bits. The library allows 2,048; `gpu.py` moves a repeating texture's coordinates
there by whole textures.

**Repeat or clamp.** The result has 20 bits with its sign. A coordinate that repeats uses the lowest 12: 8 for the texel, 4 for the fraction. With `RAST_TEX_SIZE` bit 11 (u) or 12
(v) it is clamped: where the whole part is below 0, or at the level's last texel or beyond, the pixel gets that edge's texel, and the fraction becomes 0. The opposite edge's texel
is still read, with a weight of 0, and can cost a fetch (DEF-08).

## Which mip level

With `RAST_MODE` bit 7, and a texture that has its levels, each pixel is drawn from the level whose texels are about as large as the pixel. How many texels a pixel covers goes with
1/Q^2 across a triangle. So there is one number for the triangle, the triangle LOD `base` ([triangle-setup.md](triangle-setup.md)), and each pixel adds its part, in sixteenths of a
level:

    lod   = base + 32 * n - f          n: Q's leading zeros,  f: the 5 bits below Q's first 1
    level = lod >> 4, at least 0 and at most the last level

f stands in for the fraction of log2(Q), which is a little too low between two powers of two; `base` allows for half of that. That leaves an error of -0.09 to +0.15 of a level,
besides the triangle's. Without perspective the level is `(base + 96) >> 4` for the whole triangle. u and v are shifted right by the level before they are split into texel and
fraction.

`RAST_TEX_LOD` changes the choice, for each texture by itself: a **LOD bias** (signed, sixteenths of a level, added in triangle setup), or a **fixed level** for all pixels,
whatever Q is (`Raster.mip`).

There is one level for both directions, chosen by the one in which the texture is squeezed most. So a surface seen obliquely is blurred along the other. There is no anisotropic
filter; the library makes up for a part of it with a LOD bias for the whole surface (`Sampler(anisotropy=4)`, [graphics-api.md](graphics-api.md)).

## Filtering

**Without a filter** a pixel gets the texel it lies in. **Bilinear** (`RAST_MODE` bit 5; one bit for enlarging and reducing) mixes the four texels whose centres are around it. Half
a texel is taken off u and v first; then the whole parts say which texels, and the 4-bit fractions fu and fv how much of each:

    upper = 16 * t00 + (t01 - t00) * fu,   lower = 16 * t10 + (t11 - t10) * fu
    part  = (16 * upper + (lower - upper) * fv + 128) >> 8          red, green, blue, alpha

**Alpha is filtered as a fourth part.** Between an opaque texel and a transparent one it goes from 255 to 0 by sixteenths, in ARGB1555 too, which makes a cut-out's outline smooth.
A transparent texel's colour is mixed in as well: give holes the colour of what surrounds them, not black, or use premultiplied alpha ([colour-and-alpha.md](colour-and-alpha.md)).

**Trilinear** (`RAST_MODE` bit 10, with mip levels). So that the picture does not get blurrier at a visible line, a pixel is a mix of its own level and the next smaller one, by the
LOD's lower 4 bits:

    part = own + (((next - own) * (lod & 15)) >> 4)

Below level 0 and at the last level the result is that level's colour; the second visit is made all the same. Without trilinear filtering triangle setup adds half a level to
`base`, because the pixel rounds down.

## Two textures

With `RAST_MODE` bit 13 a pixel takes a colour from each of two textures, and the two become one. The vertices have a second pair of coordinates, u2 and v2, and the same 1/w.
`RAST_TEX2_BASE` and `RAST_TEX2_SIZE` describe the second texture as the first is described, with bits of their own for bilinear (13) and trilinear filtering (17). In the library:
`Raster.texture2`.

The combine mode is `RAST_TEX2_SIZE` bits 16:14. For each of red, green and blue, with `a` of the first texture and `b` of the second:

| Bits | Mode | | Leaves the first as it is | For |
| --- | --- | --- | --- | --- |
| 0 | modulate | `(a * (b + 1)) >> 8` | white | light maps |
| 1 | modulate 2x | `min(255, (a * (b + 1)) >> 7)` | a mid grey, nearly | light maps that also brighten, detail textures |
| 2 | add | `min(255, a + b)` | black | glows, reflections |
| 3 | add signed | `a + b - 128`, stopped at 0 and 255 | a mid grey, nearly | detail textures |
| 4, 6 | mix by the vertices' alpha | `a + (((b - a) * w) >> 8)` | alpha 0 | one ground turning into another |
| 5, 7 | mix by the second texture's alpha | the same | alpha 0 | decals: moss, a poster |

- In the mixes `w = v + (v >> 7)` of the alpha v, so 0 is the first texture and 255 the second, exactly.
- Mode 4 takes the interpolated alpha by itself, without the constant alpha. `RAST_COMBINE` bit 5 says whether it makes the pixel transparent as well
  ([colour-and-alpha.md](colour-and-alpha.md)).
- **Where there is no alpha it is 255,** and only the second texture shows: in mode 4 on a triangle without vertex alpha, in mode 5 with a second texture in RGB565.
- The pixel's alpha is made with the first texture's, in every mode; the second's is used by mode 5 alone.

In the hardware every mode is one sum, `base + term * weight / 256`: the three are chosen in stage 34, the product is stage 35, the sum 36. A choice in the same clock as a product,
before or behind it, is a slow path.

**Order of the visits:** the first texture's own level, its next level, the second texture's own level, its next level. What a visit leaves for a later one is kept in one register:
visits stay in order whatever the cache does. Two visits can end in one clock (the first texture's last, and behind it the second's own level), so the count of what is on its way
(`on_the_way`) takes off up to two. Otherwise drawing would stop for ever after 64 such pixels.

**The second texture's mip level** goes by a triangle LOD of its own, from a second unit beside the first. One unit cannot do both: it takes 114 clocks, and has to be ready when
attribute setup is, which can be after 163. The first texture's LOD with an offset would be right only where u2 and v2 are a scaled copy of u and v. Light maps are nearly always
enlarged and need no levels. Detail textures do: in a corridor a 256x256 one took 37 clocks a pixel without levels and 3.2 with them (board, 2026-12-22, everything counted).

**One pass or two.** A light map can also be a second pass with the multiplying blend mode. A lit corridor takes 248,000 clocks in one pass and 432,000 in two (board, 2026-12-22,
`sw/host/corridor.py`), and in one pass the product is made with 8 bits a part, before fog and dithering.

**Light maps packed into one texture:** repeat each one's first row and column once more before it. A coordinate can, rarely, come out a sixteenth of a texel too small, and the
filter then takes a sixteenth of another surface's light.

## The texture cache

`rtl/rast/rast_cache.sv` keeps 1,024 blocks of 64 words (65,536 texels) in block RAM, of all textures side by side. It is four memories, one for each value of an address's lowest
two bits: in Morton order, four neighbouring texels are always in different ones.

**A miss.** The block is fetched, 64 words in one go: 78 clocks in simulation, 92 on the board (2026-12-29). A lookup misses four times at most. The pixels behind it wait in the
pixel queue (`rast_queue.sv`, 64 places), which gives them again in the same order.

**Direct mapped.** A block has one place, and what is kept with the place (the tag) says which block is there. `block` is the block's number, its address / 64:

    place    one texture:   block[9:0]
             two textures:  {1 if the visit is for the second texture, block[8:0]}
    tag      block[17:9], and "there is a block"          in both cases

- **With two textures the cache is split,** 512 blocks for each. Every pixel needs both. In a shared cache two blocks with the same place throw each other out at every pixel, and
  where the textures lie in the memory decides how often.
- **The tag has bit 9 in both cases,** so the place's lower bits and the tag are always the block's whole number. A hit is the right block whichever way it came in, and the mode
  can change without a flush. A block may be there twice, which wastes a place.
- **A fetched block goes to the place in which the lookup that missed looked** (`lk_top` is kept with it). Anywhere else, the lookup would miss for ever.

Fetches a frame in a corridor with light maps on everything (`sim/models/cache_study.py`, 2026-12-21; median of eight placements of the light maps, and the worst):

| Walls | Shared | Shared, 2 ways | **Split** |
| --- | --- | --- | --- |
| 8 textures of 64x64 | 486 (1,977) | 101 (115) | **145** |
| 16 of 128x128 | 851 (1,692) | 663 (682) | **755** |
| 4 of 256x256 | 984 (1,268) | 651 (675) | **800** |

Two ways in each half would save at most 0.14 ms a frame, and put a choice behind the memories, on a path that is slow already. A small cache for the light maps alone needs more
with small textures; a hash of the place helps one scene and harms the next. A victim cache saves the split 12% at most.

**What a program can do:**

- **Put textures one right after the other** (`Textures` in `raster.py`). Blocks with numbers in a row have different places, up to 1,024 of them, or 512 of each kind with two
  textures. Textures at 0x40000 and 0x50000 have the same places.
- **Draw small things with mip levels,** or nearly every pixel needs another block.
- **Prefer 128x128 to 256x256 under a light map:** 256x256 is 1,024 blocks, twice its half.

**Flush.** The cache does not notice when the memory changes. Whoever writes words of a texture, from the PC, with the 2D unit or by drawing, must flush it afterwards: `RAST_CTRL`
bit 1, `Raster.textures_changed()`. That waits for all drawing before it and takes 1,025 clocks. The library does it by itself in `Textures.add`, and when the drawing leaves a
texture (`Raster.target`).

## Drawing into a texture

With `RAST_MODE` bit 8 the surface is in Morton order, as a texture is: pixel (x, y) is at `RAST_DST_BASE` + the bits of x and y in turn. `Raster.target(texture)` sets it.

- The sides are powers of two: with others there would be holes between the pixels, and the library refuses them.
- **RGB565 only:** a written pixel has no alpha.
- The place in the depth buffer is the same Morton number, and there is one depth buffer for all surfaces. Clear it when going from one to another.
- `Raster.make_levels(texture)` draws the mip levels, each from the one before: every pixel's centre is where four texels meet, so bilinear filtering gives their mean.

## What it costs

| Option | Clocks a pixel |
| --- | --- |
| One texture, any format, repeated or clamped | 1, the same as without |
| Perspective, bilinear filter, mip levels, LOD bias | none |
| Trilinear filter | 1 more |
| A second texture, any combine mode | 1 more |
| Trilinear filter of the second | 1 more |
| A block that is not in the cache | 78 to 92 for the block |

A triangle's setup takes longer with each pair of coordinates and with perspective, but not with mip levels ([triangle-setup.md](triangle-setup.md)). A vertex has 8 bytes more for
each pair and 4 for 1/w. Measured speeds: [performance.md](performance.md).

## Where it came from

- [archive/two-textures.md](archive/two-textures.md): the second texture, and the whole cache study.
- [archive/second-texture-mip-levels.md](archive/second-texture-mip-levels.md): detail textures, and why there is a second LOD unit.
- [hist/2026-12-19-texture-cache.md](hist/2026-12-19-texture-cache.md), [hist/2026-12-19-trilinear.md](hist/2026-12-19-trilinear.md): the cache and trilinear filtering.
- [hist/2026-12-30-whole-sixteenths.md](hist/2026-12-30-whole-sixteenths.md): the 4 extra bits and the 6.
- [hist/2026-12-29-depth-test-first.md](hist/2026-12-29-depth-test-first.md): hidden pixels make no visit.
- [hist/2026-12-29-oblique-walls.md](hist/2026-12-29-oblique-walls.md): the LOD bias for oblique surfaces.
