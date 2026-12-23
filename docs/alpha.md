# Alpha: texel formats, the alpha test, alpha blending

*2026-12-21. Built, in the model, the library and the hardware, and on the board (8 of 8 seeds
meet 83.33 MHz). Not in the FPGA yet: alpha per vertex (`vertex-alpha.md`). The write-ups of how it came about:
`hist/2026-12-20-alpha-blend-back.md` (blending with one alpha for everything) and
`hist/2026-12-21-pixel-alpha.md` (an alpha for every pixel, the texel formats, the alpha test).*

Three things that belong together, because they are one value and its two users:

- **A pixel's alpha**, 0 to 255: how opaque the pixel is. It comes from a register (the constant
  alpha) and from the texture, if the texture's texel format has alpha.
- **The alpha test** draws a pixel or leaves it out, by its alpha.
- **Alpha blending** mixes a pixel with what the framebuffer has at its place, by its alpha.

Either user works without the other. What each is for:

| To draw | Texel format | Alpha test | Blending | Depth write |
| --- | --- | --- | --- | --- |
| A cut-out: fence, leaves, grating, sprite outline | ARGB1555 | at least 128 | off | on |
| Glass, water, a ghost: evenly translucent | any | off | over, constant alpha below 255 | off |
| Fading a whole object in or out | any | off | over, constant alpha changing | off |
| Smoke, a decal with soft edges | ARGB4444 | greater than 0 (optional: saves memory accesses) | over | off |
| A glow, sparks, light | ARGB4444 | greater than 0 (optional) | additive | off |

![A pixel's alpha](diagrams/alpha.svg)

## A pixel's alpha

    pixel alpha = (constant alpha * (texture alpha + 1)) >> 8

- **The constant alpha** is bits 7:0 of `RAST_BLEND`, 255 after reset. It is one value for
  everything drawn while it stands.
- **The texture alpha** is the texture's alpha at the pixel, after filtering. Without texture,
  and with a texture whose format has no alpha, it is 255.

255 stands for 1 on both sides: with the texture's alpha at 255 the pixel's alpha is the constant
exactly, and with the constant at 255 it is the texture's exactly. The product is never more than
either and at most 1 below the exact one. It is the same arithmetic as the texture's colour times
the pixel's colour.

### Texel formats

What a texel's 16 bits are is part of binding the texture: bits 10:9 of `RAST_TEX_SIZE`.

| Bits 10:9 | Format | Bit 15 … bit 0 | Alpha |
| --- | --- | --- | --- |
| 0 | RGB565 | 5 red, 6 green, 5 blue | none: counts as 255 |
| 1 | ARGB1555 | 1 alpha, 5 red, 5 green, 5 blue | 0 or 255 |
| 2 | ARGB4444 | 4 alpha, 4 red, 4 green, 4 blue | 16 steps: 0, 17, 34 … 255 |
| 3 | (taken for 2) | | |

Each part is widened to 8 bits by repeating its upper bits below (four bits `abcd` become
`abcdabcd`), so the largest value of a part is 255 and the smallest 0 in every format.

**The alpha is filtered like a colour.** It goes through the bilinear filter, and with trilinear
filtering through the mix of two mip levels, as a fourth part next to red, green and blue. So
between an opaque texel and a transparent one the alpha goes from 255 to 0 by sixteenths, also in
ARGB1555: a cut-out tested against 128 has a smooth outline through the middle of that ramp, not
texel-sized steps. Without filtering the outline follows the texels.

**A transparent texel's colour still counts.** The filter mixes it into the texels next to it
before anything looks at the alpha. Give a hole the colour of what surrounds it, not black, or the
edges go dark.

**Mip levels.** `texture_words` makes them on the PC: a texel's alpha is the mean of the texels
it covers (in ARGB1555: opaque if at least half of them are), and its colour is their mean
weighted by their alpha. A thin opaque feature therefore disappears from the small levels of an
ARGB1555 texture once it covers less than half a texel: far away, a lattice's slats go.

**What cannot be done:** the rasteriser writes RGB565, so a texture with alpha cannot be drawn
into, and `Raster.make_levels` refuses one. Its words come from the PC.

## The alpha test

`RAST_ALPHA_TEST` (+0x5C): bits 7:0 the alpha reference value, bits 10:8 the alpha compare
function. The function is three bits, one for each way the comparison of the pixel's alpha with
the reference value can come out, as for the depth:

| Bits 10:8 | Function | A pixel is drawn if its alpha is |
| --- | --- | --- |
| 0 | never | (none is) |
| 1 | less | below the reference value |
| 2 | equal | the reference value |
| 3 | lequal | at most the reference value |
| 4 | greater | above the reference value |
| 5 | notequal | not the reference value |
| 6 | gequal | at least the reference value |
| 7 | always | (every one is: the test is off) |

After reset the register is 0x700: always. There is no separate switch.

A pixel that fails writes nothing: no colour, **no depth**, and with blending on its place in
the framebuffer is not read. It costs one clock and no memory access, like a pixel that fails the
depth test, and it is counted as a pixel that was not written. That makes a cut-out an opaque
thing: it is drawn in any order, with the depth test and the depth write on, and what is drawn
behind it later shows through its holes.

The test looks at the pixel's alpha, which includes the constant alpha, also with blending off.
With the constant at 255 (the reset value) that is the texture's alpha alone.

## Alpha blending

`RAST_BLEND` (+0x58): bits 7:0 the constant alpha, bit 8 blending on, bits 10:9 the blend mode.
After reset 0xFF: off, constant alpha 255. The blend mode without bit 8 does nothing.

A blended pixel reads the framebuffer word at its place, widens it to 8 bits a part, and mixes,
for each of red, green and blue, by the blend mode:

    weight = alpha + (alpha >> 7)                                    0 .. 256
    0 over:           there + (((part - there) * weight) >> 8)
    1 additive:       min(255, there + ((part * weight) >> 8))
    2 multiplying:    (there * (part + (part >> 7))) >> 8
    3 premultiplied:  min(255, part + there + ((-there * weight) >> 8))

With alpha 255 "over" gives the pixel's colour exactly, with 0 what was there exactly. Dithering
and the cut to RGB565 come after the mixing. The framebuffer has no alpha of its own: nothing is
stored but the colour.

**Multiplying (BLD-10)** is what is there times the pixel: white leaves it, grey darkens it,
black makes it black. The alpha plays no part in the mix (the alpha test still looks at it). It
is for light maps and shadows: draw the wall with its texture, then once more with its light map
in this mode, with the depth compare function "equal". In fog, the second pass wants a white fog
colour, so that it fades to "leaves what is there".

**Premultiplied alpha (BLD-16)** is "over" for a colour that was multiplied by its alpha
beforehand, in the texture (`Textures.add(..., premultiplied=True)` does it, in every mip
level): the pixel as it is, plus the rest of its alpha of what is there. Two things come of it.
The filter no longer mixes the colour of a transparent texel into its neighbours, because that
colour is black and counts for nothing, so the note above about the colour of holes does not
apply. And a texel may have a colour with an alpha of 0: it is then added, so one texture can
cover in one place and glow in another. The constant alpha here only says how much of what is
there shows through; to fade the whole thing the colour has to be darker by as much (the
triangle's colour does that). **A premultiplied pixel is not put in fog**, whatever the mode
register says: fog would give the fog's colour to transparent pixels, and that would be added.

In the blender all four are one sum and one product a part, `base + (term * weight >> 8)`; the
blend mode chooses the three operands, and nothing after that stage knows the mode:

| Blend mode | base | term | weight |
| --- | --- | --- | --- |
| over | there | part - there | the alpha |
| additive | there | part | the alpha |
| multiplying | 0 | there | the pixel's own part |
| premultiplied | there + part | -there | the alpha |

**The order is the program's.** A blended pixel is mixed with what is there *when it is drawn*,
so what is seen through something must be drawn before it:

1. everything opaque, cut-outs included, in any order, with depth test and depth write on;
2. the translucent things from far to near, with the depth test on and the depth write off
   (`depth(write=False)`), so that opaque things hide them and they do not hide each other.

For a closed translucent solid: its far faces, then its near faces (`draw_solid(..., back=True)`
and again with `back=False`). Additive blending does not need the far-to-near order: sums come
out the same either way.

## From the library (`sw/host/raster.py`)

    textures = Textures(r, 2 * 320 * 240)

    # A cut-out. Opaque texels argb1555(r, g, b), holes argb1555(r, g, b, 0).
    fence = textures.add(rows, format="argb1555")
    r.texture(fence, filter=True)
    r.alpha_test()                       # "gequal", 128
    ...draw it like anything opaque...
    r.alpha_test(False)

    # Glass: one alpha for the whole thing.
    r.depth(write=False)
    r.blend(True, 115)                   # a little under half
    ...far faces, then near faces...
    r.blend(False)
    r.depth()

    # A glow: the texture says how much, per pixel; added to what is there.
    glow = textures.add(rows, format="argb4444")     # texels argb4444(r, g, b, a)
    r.texture(glow)
    r.depth(write=False)
    r.blend(True, 255, add=True)
    r.alpha_test("greater", 0)           # pixels that would add nothing are not read or written
    ...
    r.alpha_test(False); r.blend(False); r.depth()

| | |
| --- | --- |
| `Textures.add(rows, size, levels, format)` | Puts a texture into the memory; `format` is one of `TEX_FORMATS`: `"rgb565"`, `"argb1555"`, `"argb4444"` |
| `argb1555(r, g, b, a=255)`, `argb4444(r, g, b, a=255)` | A texel's word from 8-bit parts |
| `texture_words(rows, size, levels, format)` | The words with their mip levels, as `Textures.add` writes them |
| `Raster.texture(texture)` | Binds it, format included (`RAST_TEX_SIZE`) |
| `Raster.alpha_test(func="gequal", ref=128)` | Sets the test; `alpha_test(False)` is "always" |
| `Raster.blend(on=True, alpha=None, add=False, mode=None)` | Blending on or off, the constant alpha (kept when not given), and the blend mode: `"over"`, `"add"` (or `add=True`), `"multiply"`, `"premultiplied"` |
| `Textures.add(..., premultiplied=True)` | The texture's colours multiplied by their alpha, for the premultiplied blend mode |
| `has_blend(link)`, `has_alpha_test(link)`, `has_blend_modes(link)` | Whether the design on the board has `RAST_BLEND`; `RAST_ALPHA_TEST` and the texel formats; the multiplying and premultiplied blend modes |

`python sw/host/raster.py demo` shows all of it: a ball of glass (constant alpha), a wooden
lattice (ARGB1555 and the alpha test), a lamp (ARGB4444, premultiplied alpha: its ball covers
what is behind it and the light round it is added, both from one texture in one blend mode)
and soft shadows under the solids (the multiplying blend mode, over the floor, in a white fog).
`--no-glass`, `--no-alpha` and `--no-shadows` leave them out. On a design without the two newer
blend modes the lamp is an additive glow and there are no shadows.

## How it is built

**In the engine** (`rtl/rast/rast_engine.sv`; stage numbers as in `design.md`):

| Stage | What happens to the alpha |
| --- | --- |
| 30 | The four texels from the cache are widened by the texel format to four 8-bit parts each. (Here and not a stage later: in front of the filter's arithmetic the format's choice made the design's slowest path, and four of eight placements failed.) |
| 31, 32 | Bilinear filter, the alpha as the fourth part |
| 33 | Trilinear: mixed with the other mip level's, likewise |
| 34 | Times the constant alpha: the pixel's alpha. Without texture: the constant |
| 35 | Compared with the reference value: one bit, passed or not |
| 36, 37 | (the bit and the alpha wait alongside the pixel for the depth) |
| 38 | "Passes" is this bit and the depth test's result. The depth write and the pixel's way on both hang on it |
| 39 | Into the FIFO: address, colour, alpha, dither number |

**In the blend unit** (`rtl/rast/rast_blend.sv`), between the engine's FIFO and the memory:

- Without blending a pixel is dithered, cut to 16 bits and written: one memory access.
- With blending the unit asks the memory for the word at the pixel's address and puts the
  pixel, with its alpha, into a FIFO to wait for the answer. Answers come back in the order of
  the reads. Six stages mix (widen the word, make the weight, multiply, add, dither, cut), and
  the results collect in a second FIFO.
- **Reads and writes go in batches.** The SDRAM does one access a clock while it keeps doing the
  same thing and loses clocks at every changeover between reading and writing. So the unit reads
  for as long as pixels arrive, up to 56 of them (its FIFOs hold 64: `BLEND_FIFO`), and when all
  answers are in and no pixel is at the door it writes all that it has finished; then it reads
  again.
- **Two readers on one memory port.** The memory's answers carry no name, and the texture cache
  reads through the same port. `rasteriser.sv` never lets both have reads on the way: the
  cache's fetches wait while the blend unit's answers are due, and the other way round.
- **No pixel is read while an older write to its place is still on the way**, because a triangle
  has each pixel once and the next triangle does not start before this one is written. That wait
  is per triangle and is what blending costs small triangles (see below).

## What it costs

Measured on the board, two triangles that fill 320 x 240, ten times, bilinear filtering:

| | Written, of 768,000 pixels | Clocks a pixel |
| --- | --- | --- |
| Textured, opaque (RGB565) | 768,000 | 1.12 |
| A cut-out (ARGB1555), alpha test at 128 | 436,600 | 1.06 |
| Blended by the texture's alpha (ARGB4444), no test | 768,000 | 2.59 |
| The same with the alpha test "greater than 0" | 432,000 | 1.67 |
| Blended, one colour, no texture (over or additive) | 768,000 | 2.59 |

- **The alpha test is free**, and a failed pixel is cheaper than a drawn one.
- **A blended pixel is 2.3 times an opaque one**: a read and a write, and the changeovers between
  batches. About 32 million blended pixels a second against 75 million opaque ones.
- **The alpha test in front of blending pays**: pixels that would change nothing are neither
  read nor written.
- **Small triangles pay per triangle**: 960 triangles of 24 pixels took 4.26 clocks a pixel
  opaque and 6.38 blended, about 50 clocks a triangle more, because a blended triangle's pixels
  have to be in the memory before the next triangle starts. (Measured on the build with the
  larger batches below; 24 pixels are one batch in either.)
- **Larger batches were tried and not kept**: with FIFOs of 512 a blended pixel takes 2.13
  clocks, for 3.7 MHz of mean timing margin (the FIFOs become block RAM). `BLEND_FIFO` is a
  parameter of `rasteriser.sv`.

In the design: 8 of 8 seeds meet 83.33 MHz, mean 86.3 MHz (89.9 before blending came back, 89.5
with constant-alpha blending). 13,687 flip-flops, against 12,713 before the depth state and
blending; 24 multipliers, one more than with constant-alpha blending (the alpha's product; the mix
has three); 158 block RAMs, as before the pixel's alpha.

## Not built

- **Alpha per vertex.** Postponed: it is an eighth interpolant, one more word per vertex and
  more triangle setup, and belongs with the setup work of `goal-10k-tris.md`. It would be a
  third factor in the product above.
- **Other blend modes.** There are four. Configurable blend factors (BLD-11) would need a
  second multiplier a colour part; destination alpha would need a framebuffer that stores
  one.
- **Drawing into a texture with alpha.**
- **A stipple ("screen door") mask**, which thins a surface out by a pattern with no read at
  all: noted in `plan.md`.
- **Sorting.** The order of translucent things is the program's business.

## Where it is checked

- **The model** (`sim/models/raster_model.py`, sections "What happens to a pixel", "The texture",
  "Blending") defines all of it; `sim/cocotb/test_raster_model.py` has its tests, from
  `test_blend` and `test_texel_formats` on.
- **The blend unit alone**: `sim/cocotb/test_rast_blend.py` (every pixel with an alpha of its
  own, against exact fractions) and the proof `formal/rast_blend.sby` (where the pixels are, that
  neither FIFO overflows, that nothing is read while the writing goes on).
- **The rasteriser against the model**: `sim/cocotb/test_rasteriser.py`: `blended`,
  `pixel_alpha`, `any_parameters`; and two tests that say themselves what must be in the memory,
  `alpha_compare_functions` and `cut_out`.
- **The board against the model**: `python sw/host/raster.py check` draws with random texel
  formats, alpha tests and blending on a design that has them.
