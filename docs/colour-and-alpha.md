# Colour and alpha

A pixel's colour and alpha, from the vertices to the memory. `sim/models/raster_model.py` defines the result bit for bit; the hardware is `rtl/rast/rast_engine.sv`,
`rast_persp_color.sv`, `rast_fog.sv` and `rast_blend.sv`. How a texture, or two of them, gives a colour is in [texturing.md](texturing.md), the registers are in
[command-stream.md](command-stream.md), the capabilities in [gpu-spec.md](gpu-spec.md) (SHD-..., BLD-...).

![The way of a pixel's colour and alpha](diagrams/alpha.svg)

A pixel comes here only if it passed the depth test. Its colour is worked out with 8 bits each of red, green and blue, and its alpha with 8 bits: 0 is transparent, 255 opaque. In
this order (fog is not in the drawing):

1. the vertices' colour and alpha, interpolated
2. the texture's colour combined with it; the alphas multiplied
3. the alpha test
4. fog
5. blending with what is in the memory
6. dithering, and the write as RGB565

**Multiplying by an 8-bit number.** 255 has to mean 1. Where a factor may be a little too small, it is `(a * (b + 1)) >> 8`: exact for b = 255, and 0 for a = 0. Where something is
mixed, both ends must be exact, and the weight is `w = b + (b >> 7)`, 0 to 256.

## The vertices' colour and alpha

Without shading (`RAST_MODE` bit 2 off) a triangle has one colour, `RAST_COLOR`, in RGB565. With it each vertex has 8 bits of red, green and blue, in two 16-bit words: red and
green, alpha and blue.

**Vertex alpha** (`RAST_MODE` bit 12, only with shading) is the upper byte of the second word. That byte is there in any case, and a program that does not use it may leave it 0. So
it needs a mode bit of its own, or such triangles would vanish. Without the bit the vertices' alpha counts as 255. For alpha alone, make the vertices white.

**Linear.** Colour and alpha are interpolated evenly across the screen, as 8.16 numbers. Half a step is added in setup, so that taking the upper 8 bits rounds to the nearest.

**In perspective** (`RAST_MODE` bit 14, only with shading and perspective; with a texture or without). On a large triangle seen at an angle a linear colour moves against the
texture, and a seam shows between the two triangles of a rectangle. In perspective, what is interpolated is C, and the pixel divides it by the same Q as its texture coordinates:

    vertex   C = (c * 2^20 * Q + 2^27) >> 28
    pixel    c = (((bits 32..15 of C << n) * r >> 16) + 128) >> 8,   stopped at 0 and 255

n and r are Q's leading zeros and reciprocal, from the texture's division ([texturing.md](texturing.md)).

- **Why 2^20.** It is the most that keeps C below 2^31. It makes a colour 16 times as large as the texture coordinates' format would. In random triangles 0.15% of the pixels then
  differ from the exact colour rounded, all by one step. With 2^18 it is 0.46%, with 2^16 1.8% (the model's arithmetic, 626,000 pixels, 2026-12-30).
- **18 bits of C are enough,** without the 4 more that texture coordinates have: a colour needs 8 bits, not 12.
- **The result is stopped** because Q has few bits left where a triangle reaches very far away. The quotient can then come out below 0 or above 255, and would wrap from white to
  black.
- **A linear colour goes the same way,** with n = 7 and r = 65536, which gives its upper 8 bits exactly; it is not rounded again and not stopped. So there is one path, and all
  pixels stay in order.

![Left linear, with a seam; right in perspective](archive/perspective-colour.png)

It is an option (`Raster.perspective_color()`) because it lengthens setup, and on small triangles nobody sees it. `gpu.py` has it on. Without a texture the vertices then need 1/w
as well.

## With a texture

`RAST_COMBINE` bits 2:0 say how the texture's colour `t` (that of two textures, if there are two) is combined with the triangle's own colour `c`, each of red, green and blue by
itself. `Raster.color_combine` sets it.

| Bits | Mode | | Leaves the texture as it is | For |
| --- | --- | --- | --- | --- |
| 0 | modulate | `(t * (c + 1)) >> 8` | white | light at the vertices |
| 1 | modulate 2x | `min(255, (t * (c + 1)) >> 7)` | 127 | light that also brightens |
| 2 | add | `min(255, t + c)` | black | highlights, a flash of white |
| 3 | add signed | `t + c - 128`, stopped at 0 and 255 | 128 | brighter and darker |
| 4 to 7 | decal | `c + (((t - c) * w) >> 8)`, w from the texture's alpha | | a logo on paint |

Without a texture the colour is `c` in every mode. Each mode is one sum, `base + term * weight / 256`: the three are chosen in stage 37, multiplied in 38 and added in 39. The
choice has a stage of its own on purpose; in the same clock as the product it is a slow path. In decal mode the alpha is the first texture's. A texture without alpha covers the
colour completely.

![Above: modulate, modulate 2x. Middle: add, add signed. Below: decal, and modulate on blue](hist/2026-12-22-colour-combine-modes.png)

## A pixel's alpha

    own   = (constant * (vertices' + 1)) >> 8
    alpha = (own * (texture's + 1)) >> 8

- **Constant alpha:** `RAST_BLEND` bits 7:0, 255 after a reset. It fades a whole object.
- **Vertices' alpha:** 255 without the mode bit, or with `RAST_COMBINE` bit 5.
- **Texture's alpha:** the first texture's, filtered. 255 without a texture, in RGB565, or with `RAST_COMBINE` bit 4.

The two bits are for an alpha that has done its work already: the texture's in decal mode (the library sets bit 4 there by default), the vertices' where it mixes two textures. (Two
textures can be mixed by the vertices' alpha or by the second texture's: these are combine modes 4 and 5 of `RAST_TEX2_SIZE`, in [texturing.md](texturing.md).) All three factors
count for the alpha test too, also with blending off.

## The alpha test

`RAST_ALPHA_TEST`: bits 7:0 are a reference value, bits 10:8 the function. A pixel is drawn if its alpha is less than (bit 8), equal to (bit 9) or greater than (bit 10) the
reference; the bits can be combined. All three is "always", as after a reset; none is "never". There is no other switch.

A pixel that fails writes no colour and no depth, and what is in the memory is not read. This holds for drawing of depth only (`RAST_DEPTH` bit 19) too. It has made its visits to
the texture all the same. That is why the depth is read before the texture but written after this test: a hole in a fence must not hide what is behind it.

## Fog

With `RAST_MODE` bit 9 a pixel's colour moves towards `RAST_FOG_COLOR`, the more the deeper it is. How much is in a table of 64 amounts, 0 to 255, for the depths 0, 1024, 2048 and
so on (`RAST_FOG_TABLE`; a reset does not clear it):

    i      = depth >> 10
    amount = t[i] + (((t[i+1] - t[i]) * ((depth >> 2) & 255)) >> 8)          beyond the last entry: t[63]
    w      = amount + (amount >> 7)
    part   = (c * (256 - w) + F * w) >> 8

- The last line is `c + (((F - c) * w) >> 8)` written with two products, with the same result for every value. These products need no difference first, so a stage has a product or
  a sum and not both.
- Fog goes by depth, which is not the distance: with perspective most of the depth's range is near the eye. `Raster.fog` takes a function of the depth and makes the table.
- Fog is on the pixel's own colour, before blending. For the multiplying mode set the fog's colour to white, for the additive mode to black, or the fog is counted twice. In the
  premultiplied mode the hardware leaves fog out, because it would add the fog's colour where the pixel is transparent.

## Blending

With `RAST_BLEND` bit 8 a pixel is mixed with what is in the memory. `c` is its colour, `d` what is there, widened to 8 bits, and `w = alpha + (alpha >> 7)`:

| Bits 10:9 | Mode | | For |
| --- | --- | --- | --- |
| 0 | over | `d + (((c - d) * w) >> 8)` | glass, smoke, fading |
| 1 | additive | `min(255, d + ((c * w) >> 8))` | glows, sparks |
| 2 | multiplying | `(d * (c + (c >> 7))) >> 8` | light maps, shadows |
| 3 | premultiplied | `min(255, c + d + ((-d * w) >> 8))` | textures multiplied by their alpha |

- The multiplying mode takes no notice of alpha. The alpha test does.
- The memory has no alpha: a surface always counts as opaque.
- Here too each mode is `base + term * weight / 256`, one multiplier for each part.

**Reading and writing in batches.** The SDRAM loses many clocks when it turns from reading to writing. So `rast_blend.sv` reads the places of up to 56 pixels, as long as pixels
come, and then writes all of them (`BLEND_FIFO` is 64). With batches of 504 a pixel takes 2.13 clocks and not 2.59 (board, 2026-12-20), but the FIFOs are then block RAMs, whose
words come late in the clock, and that costs timing margin. All of a triangle's pixels are in the memory before the next one starts, so triangles that overlap are blended in order.
Many small translucent triangles are slow for the same reason.

## Dithering

With `RAST_MODE` bit 3 the 8 bits of a part are rounded up or down to the memory's 5 or 6 by a pattern of 4 x 4 pixels. It is the last step, after blending. A part is first put on
a scale on which the memory's own colours are whole steps: `r - (r >> 5)`, `g - (g >> 6)`. So a colour that the memory can hold comes out as it is, without a pattern. Without
dithering the lower bits are cut off.

## Rules for a program

| To draw | Texel format | Alpha test | Blending | Depth write |
| --- | --- | --- | --- | --- |
| A cut-out: fence, leaves, a sprite | ARGB1555 | at least 128 | off | on |
| Glass, water; an object that fades | any | off | over, constant alpha | off |
| Smoke, a trail, soft edges | ARGB4444, or alpha at the vertices | greater than 0 | over | off |
| A glow, sparks | any | off | additive | off |
| A shadow, a light map in a second pass | RGB565 | off | multiplying | off, depth test "equal" for a light map |

- **Opaque things first,** cut-outs with them, in any order. Then the translucent ones from far to near, with the depth test on and depth write off. Nothing sorts them in the FPGA.
- **Additive things** need no order among themselves, and neither do multiplying ones.
- **A closed translucent body:** first its far side (cull the front faces), then its near side.
- **Alpha test "greater than 0" with blending** costs nothing and saves the read and the write of every pixel that is not there.
- **Holes in a texture** need the colour of what surrounds them, because the filter mixes it in; black gives dark outlines. A premultiplied texture has no such trouble
  (`Textures.add(..., premultiplied=True)`).
- **In the premultiplied mode alpha only takes away what is behind.** To fade such a thing, make the vertices' colour darker by as much as the alpha. A texel with alpha 0 and a
  colour is a glow, so one texture can cover here and glow there.
- **A mode that is left on stays on.** Alpha test, combine modes and blending are state, not part of a triangle.

## What it costs

| Option | Clocks a pixel |
| --- | --- |
| Shading, vertex alpha, colour in perspective, combine modes, alpha test, fog, dithering | none |
| Blending, any mode | about 1.5 more: a read of the memory, and turning it round |
| A pixel that fails the alpha test | its visits to the texture, no access to the memory |

A blended pixel took 2.59 clocks on the board where an opaque one took 1.11, and 1.67 where the alpha test took out 44% of the pixels (2026-12-20 and 21, triangles that fill the
screen; [performance.md](performance.md)). Colours, vertex alpha and colour in perspective make a triangle's setup longer: [triangle-setup.md](triangle-setup.md).

## Where it came from

- [archive/alpha.md](archive/alpha.md): alpha test, texel alpha and blend modes. [hist/2026-12-20-alpha-blend-back.md](hist/2026-12-20-alpha-blend-back.md): the batches, with what
  other sizes gave.
- [archive/vertex-alpha.md](archive/vertex-alpha.md): vertex alpha, the combine modes, mixing two textures.
- [archive/perspective-colour.md](archive/perspective-colour.md): colour in perspective, and how many bits it needs.
- [hist/2026-12-30-fog-in-two-products.md](hist/2026-12-30-fog-in-two-products.md): the form of the fog's sum.
- [hist/2026-12-29-depth-test-first.md](hist/2026-12-29-depth-test-first.md): depth read early and written late.
