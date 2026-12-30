# Perspective-correct colour and alpha: design

*Note of 2026-12-30: with version 3 of the registers every triangle comes from the vertex buffer, and `RAST_PARAM`, `RAST_MODE` bit 11 and the formats `pc_setup` and `unindexed` are gone (`draw-calls.md`, step 2). What the text says of them no longer matters.*

*2026-12-22. ATT-07. Agreed with the user the same day. In the reference model and the library since then
(`hist/2026-12-22-colour-in-perspective-model.md`), and in the FPGA and on the board (`hist/2026-12-22-colour-in-perspective-in-the-fpga.md`).
The text is the design as it was agreed: its counts of clocks and of hardware are estimates, and "As built" below has the measured ones.
The precision is measured (`sim/models/persp_colour_study.py`).*

## What is wrong today

A vertex's colour and alpha are interpolated straight across the screen, and texture coordinates in perspective. On a triangle seen at an angle the two
do not go together: halfway across the screen is not halfway across the floor.

![Today, and right](perspective-colour.png)

A floor of two triangles, blue mixed with yellow by an alpha at the corners: 0 on the left side, 255 on the right. Left: as it is drawn today. The seam between
the two triangles shows. Right: as it should be (drawn today with 1,152 small triangles).

In the study, over 32,456 random triangles, with vertices up to 4,000 times as far as the nearest, linear colour is off by 44 of 255 on average. That is harsher than a real
scene: for a small triangle, or one that faces the viewer, the difference is nothing.

## The idea

The texture coordinates are right because `u / w`, `v / w` and `1 / w` are what is interpolated, and each pixel divides. Colour can go the same way: `C = c * Q` at the
vertices, and `c = C / Q` at the pixel. `Q` is there, and so is its reciprocal at every pixel. What a colour's part needs of its own is a shift and a multiplication.

## What a program sees

| Register | Bit | |
| --- | --- | --- |
| `RAST_MODE` +0x0C | 14, new | Colour and alpha in perspective. Counts only with shading (bit 2) and perspective (bit 6), for indexed triangles: for one sent on `RAST_PARAM` the hardware takes no notice of it |
| `RAST_CAPS` +0x68 | 14, new | The design has it |

The version stays 2: with the bit at 0 everything is drawn as today, to the bit.

**A vertex does not grow** where it has 1/w already. **Without texture** a vertex has no 1/w today, and bit 6 does nothing. With bit 14 it counts there too: a new
combination, VTX-11, with x, y, z, colour and 1/w in 7 words.

**In the library** `ws`, the distances, are what says "perspective". Today they are dropped for a triangle without texture. The setting is a call,
`perspective_color()`, off at first.

## The arithmetic

At the vertices, for each of red, green, blue and alpha (0 to 255), with `Q` as for the texture:

    C = (c * 2**20 * Q + 2**27) >> 28

At the pixel, with `n` and `r` that the texture's division has worked out from `Q` (`rast_persp.sv`):

    c = (((C << n)[32:15] * r >> 16) + 128) >> 8        stopped at 0 and 255

It is the sum for `u`, with the colour 16 times as large. Why 16, measured on 626,000 pixels against exact fractions:

| Colour moved up by | Worst error, in steps of 255 | Not the exact colour, rounded |
| --- | --- | --- |
| 1 | 0.57 | 1.76 % |
| 4 | 0.25 | 0.46 % |
| **16** | **0.07** | **0.15 %** |

That is with vertices up to 4,096 times as far as the nearest, which is all that `triangle()` lets through; no pixel was out by more than one step, and none left 0 to 255. 16 is also
the most that fits: `C` stays below 2**31.

**It is stopped all the same.** A batch may have any vertices together, and where one is very far away `Q` has few bits left: white at `Q` = 100 comes out as 256, which
would be black, or an alpha of 0. Of 430,845 pixels with vertices 10,000 to 100 million times as far, one left the range, and five were more than one step off (by 5 at the most).

## In the hardware

- (Since 2026-12-30 S and T have 22 bits in the pixel's division, `hist/2026-12-30-whole-sixteenths.md`. A colour has 18 as described here: a 256th of a step is fine enough.)
- **Primitive assembly** makes `C` with the multiplier that makes S and T. The step that makes those takes six clocks a value: for twelve values 72, less the 6 in which the colours are
  copied today, so **66 clocks** a triangle more, on about 310. With a step of its own, a product every second clock as fast as the list takes the two words, 24 and a few to start, less the
  same 6: **about 22**. Proposed: the second. Without texture 15 to 45 more than that, since 1/w has to be read and scaled.
- **The list** has room. A colour's six words of gradients lie at 25 to 42, alpha's at 74 to 79. That is 24 places, and `C` needs 24: each part's go where its results will be, as
  with S and T. No place more.
- **Attribute setup** takes no clock more for the colours: it reads two words a vertex in the same six clocks. Without texture there is one attribute more, Q: 6 clocks.
- **The engine:** the four interpolators grow from 24 bits to 32. In `rast_persp.sv` each part gets a shift and a multiplier: **four** multipliers more (42 of 156). The spec's line
  said three, from before there was alpha. A few hundred LUTs, most of them for the shifts.
- **Linear colour goes the same way,** with `n = 7` and `r = 65536`: only a shift, and what comes out is the colour's whole part, to the bit (in the study, every value). So there is one way for a colour, and one choice, of `n`, `r` and the half
  that rounds (attribute setup has added it to a linear colour already, and must not to `C`), in place of a choice for each part at the end.
- **No clock a pixel more, and no pipeline stage more:** the division takes its 20 clocks anyhow, and the colour waits beside it.

### The risk

**Timing,** in one place: the reciprocal feeds two multipliers now, and would feed six, and `n` six shifts in place of two. Copies of those registers are the first remedy. The multipliers
have a register on either side.

**Size of the delay line:** four times 18 bits have to wait for the reciprocal, where 32 bits wait today.

### As built

| | Estimate | Measured |
| --- | --- | --- |
| Clocks a pixel | none | none |
| Setup, with texture | about 22 | 12 for the three colours, 18 with alpha; on the board 338 clocks a small triangle and 350 |
| Setup, without texture | 15 to 45 on top of that | 35, or 41 with alpha, and one for each bit that 1/w is moved |
| Multipliers | 4 | 4 (42 of 156) |
| Pipeline stages | none | none (45) |

It is less because the colours' words are asked for while the step before still writes, so that a vertex takes two clocks a part and no more. The dividing is a module of its own,
`rtl/rast/rast_persp_color.sv`, and not part of `rast_persp.sv`, which gives it `n` and `r`. It keeps its own registers for the two, which is what the fan-out needed: 15 of 16
placements meet 83.33 MHz, and the one that does not fails in attribute setup's first multiplier.

To see it: `raster.py demo`, whose floor is lit at its corners, and the same with `--linear-color` (`hist/2026-12-22-demo-lit-floor.md`).

## Decided

1. **Indexed triangles only.** In a list of three vertices ("unindexed") the PC would have to send `C` itself, 24 words in place of 6, and the word order would get one more
   exception. `pc_setup` is obsolete. Colour stays linear in those two formats.
2. **A quality setting that a program turns on,** as trilinear filtering is. It costs no clock a pixel, but about 22 clocks a triangle, which small triangles pay for a difference that
   cannot be seen on them. (Proposed was: on by itself wherever a triangle has colours and `ws`. The user wants it optional.) So programs that do not ask for it draw what they drew.
3. **Without texture too** (VTX-11). Otherwise a plain coloured floor stays wrong, while the textured one beside it is right.

## The order of the work

1. The reference model and the library, with tests against exact fractions. **Done** 2026-12-22.
2. The FPGA against the model: primitive assembly and attribute setup, then the engine. **Done** 2026-12-22.
3. 16 placements, then the board. **Done** 2026-12-22 (seed 13, 93.00 MHz).
