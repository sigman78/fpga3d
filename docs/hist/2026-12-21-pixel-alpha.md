# An alpha for every pixel: texture alpha, the alpha test, blending by it

*2026-12-21 · on the board; 8 of 8 seeds meet 83.33 MHz · branch `alpha-blend-2`*

Alpha blending came back on 2026-12-20 with one alpha for a whole draw call. The user asked for
an alpha test on top of it, "useful trick for cut-outs and such", and in the same message where
the alpha comes from in this design: per vertex, interpolated? It comes from a register. I
answered that in three lines and started building the narrowest thing that would make a cut-out
work: a one-bit texture alpha that only the alpha test looked at, with the blend weight left
constant. The user stopped me: the question had been whether blending makes sense at all without
texture formats or per-vertex alpha, and an alpha test without them is useless.

They were right on both. A constant alpha does glass, water and fading a whole object. It does
not do soft edges, smoke, glows, decals or sprite outlines, which is most of what blending was
for on the hardware of that time; and with a constant alpha all pixels of a triangle pass an
alpha test together or fail it together. What had been built was the back half of blending (read
the framebuffer, mix, write) without a source for the alpha. And my cut would have fixed the test
and left blending as limited as before.

## The design agreed

One alpha per pixel, and two users of it:

    pixel alpha = constant alpha * texture alpha          (255 stands for 1)

- **Texture alpha**, by texel format (`RAST_TEX_SIZE` bits 10:9): RGB565 as before (alpha 255),
  ARGB1555 for cut-outs, ARGB4444 for soft and translucent things. The user wanted both formats
  with alpha.
- **The alpha test** (`RAST_ALPHA_TEST`, +0x5C): a reference value and a compare function, the
  same eight as the depth's, "always" after reset. A pixel that fails writes nothing.
- **Blending** weights each pixel by its own alpha.
- **Vertex alpha**: postponed by the user. It is an eighth interpolant and one more word per
  vertex, and makes triangle setup longer, which is what the 10,000-triangle proposal is trying
  to shorten.

## Decisions inside it

- **The product is `(constant * (texture + 1)) >> 8`**, the same arithmetic as a texture's colour
  times the pixel's colour. With the texture's alpha at 255 it is the constant exactly, so
  everything blended before this change comes out bit for bit as it did; with the constant at 255
  it is the texture's alpha exactly.
- **The alpha is filtered as a fourth colour part**, through the same bilinear and trilinear
  stages. So a one-bit alpha gives a border that goes from 255 to 0 by sixteenths, and a cut-out
  tested against 128 has a smooth outline, not texel-sized steps.
- **The alpha test is before the depth write.** A failed pixel leaves no depth, so a cut-out is
  drawn like any opaque thing: in any order, with the depth buffer. It also is not read for
  blending: with both on, the test saves the memory accesses of the pixels that would change
  nothing.
- **The constant alpha counts for the test too**, also with blending off. The test looks at "the
  pixel's alpha", and there is one such thing.
- **Mip levels of a texture with alpha** (`texture_words`): a texel's alpha is the mean of those
  it covers (with one bit: opaque if at least half are), its colour their mean weighted by alpha.
  Otherwise the colour of the holes gets into the edges of what is around them.
- **A texture with alpha cannot be drawn into**, nor its mip levels drawn (`make_levels`): the
  rasteriser writes RGB565. `make_levels` refuses one.
- **Format 3 is taken for ARGB4444**, so every value of the two bits has a meaning and the
  hardware's decoder is one bit for "4444" and one for "1555".

## In the hardware

- `rast_regs.sv`: `tex_format`, `alpha_func`, `alpha_ref`.
- `rast_engine.sv`: a texel is widened to four 8-bit parts by format where it was widened to
  three; the filter's arrays have four parts; stage 34 multiplies the
  constant alpha by the texture's (255 without texture); stage 35 compares; the result and the
  alpha go alongside to stage 38, where "passes" is now the alpha test's result and the depth
  test's; the alpha goes into the FIFO with the pixel (8 bits more).
- `rast_blend.sv`: the `alpha` input for all pixels is gone; `in_alpha` comes with each pixel,
  waits with it in the FIFO while its read is out, and the weight is made from it in the stage
  before the multiplication.

## Checked

- The model: 259 tests. New: the three formats' widening against fractions; alpha filtered by
  sixteenths; the alpha test (a cut-out that leaves no depth, eight functions against six
  reference values and six alphas, no reads for failed pixels); blending by the pixel's alpha
  against exact fractions; mip levels with alpha.
- The blend unit: its test gives every pixel an alpha of its own; its proof passes unchanged.
- The rasteriser against the model: `alpha_compare_functions` and `cut_out` say themselves what
  must be in the memory; `pixel_alpha` draws with any format, any test, any constant, with and
  without blending and the depth buffer; `any_parameters` and `blended` got random formats and
  alpha tests.

## Faults put in

Fifteen, one at a time, each against the blend unit's test and six of the rasteriser's tests
(`registers`, `alpha_compare_functions`, `cut_out`, `pixel_alpha`, `blended`, `any_parameters`).
All fifteen were caught.

| Fault | Caught by |
| --- | --- |
| Alpha "less" is "less or equal" | `alpha_compare_functions`, `pixel_alpha` |
| The alpha test's result is not looked at | `alpha_compare_functions`, `cut_out`, `pixel_alpha`, `any_parameters` |
| A pixel that fails the alpha test still writes its depth | `cut_out`, `pixel_alpha`, `any_parameters` |
| ARGB1555 is always opaque | `cut_out`, `pixel_alpha`, `blended`, `any_parameters` |
| ARGB4444 with red and green swapped | the same |
| ARGB1555 with green's bits one too high | the same |
| With texture, the constant alpha is not multiplied in | `pixel_alpha`, `blended`, `any_parameters` |
| The texture's alpha is not multiplied in | `cut_out`, `pixel_alpha`, `blended`, `any_parameters` |
| The alpha that goes on is the next pixel's | the same |
| The alpha test's result is the next pixel's | `cut_out`, `pixel_alpha`, `any_parameters` |
| Format 3 is not taken for ARGB4444 | `any_parameters` only |
| The blend weight is from the pixel at the door, not the one whose answer came | the unit's test; four of the six |
| The blend weight is alpha, not alpha + alpha[7] | the unit's test; three of the six |
| The alpha compare function is "gequal" after reset | `registers` |
| The format bits are taken one place too low | all but `alpha_compare_functions` |

Format 3 has one test that reaches it, the one that writes any word to any register.

## Timing: the format's choice in the wrong stage

As first built, four of eight placements met the clock (78.89 to 84.02 MHz, mean 82.50), and
six of the eight had the same slowest path: from the texel format's register to the bilinear
filter's first result. I had put the widening by format where the fixed RGB565 widening had
been, in front of the filter's subtraction, multiplication and addition. For one format that
widening is wires; for three it is a multiplexer, steered by a register on the other side of the
rasteriser.

The widening is now done a stage earlier, on the way into the registers that hold the four
texels (they are 32 bits each, not 16). 64 more flip-flops; 8 of 8 seeds, 84.87 to 87.82 MHz,
mean 86.33. Before the pixel's alpha the mean was 89.46: the design has got slower by 3 MHz on
average for this feature. The slowest paths are now spread over six different places.

The board's bitstream: 87.63 MHz at the default seed, 13,687 flip-flops, 20,894 LUTs, 158 block
RAMs, 24 multipliers (one more: the constant alpha times the texture's).

## On the board

Loaded into the FPGA's SRAM. The design answers: alpha test, yes; `RAST_ALPHA_TEST` 0x700.

- **The board against the model**, `raster.py check`: 5 rounds with seed 1, then 40 rounds in
  each of the four submission formats (seeds 311, 422, 533, 644), then 20 with seed 77: every
  round and every drawn-texture test "ok". In those last 20 rounds a texture was bound 230
  times, 108 of them with a format that has alpha, and the alpha test was set to something
  other than "always" 74 times.
- **What the pixels cost**, two triangles that fill 320x240, ten times, bilinear filtering:

  | | Written, of 768,000 | Clocks a pixel |
  | --- | --- | --- |
  | Textured, opaque (RGB565) | 768,000 | 1.12 |
  | A cut-out (ARGB1555), alpha test at 128 | 436,600 | 1.06 |
  | Blended by the texture's alpha (ARGB4444), no test | 768,000 | 2.59 |
  | The same with the alpha test "greater than 0" | 432,000 | 1.67 |

  A cut-out costs what an opaque texture costs, less where it has holes. And the alpha test in
  front of blending is worth having: the pixels that would change nothing are neither read nor
  written.
- **The demo** with a lattice (one rectangle, ARGB1555, alpha test) and a glow (one rectangle,
  ARGB4444, added by its texture's alpha): 59.5 frames a second, 95.8 triangles and 3005 bytes a
  frame, the FPGA busy 3.96 ms a frame (24 %). Frames read back from the board's memory show
  the glass ball and the sky through the lattice's holes, and the glow fading to nothing at
  its rim with the crate in front of part of it.

## Not done

- Alpha per vertex: postponed by the user.
- Drawing into a texture with alpha.
- Blend factors other than the two there are (over, additive); a multiplying mode for light
  maps would need no alpha at all.
- `alpha-blend-2` is local: not merged into main, not pushed.

