# Vertex alpha, and how the vertex colour and the textures are combined: design

*Note of 2026-12-30: with version 3 of the registers every triangle comes from the vertex buffer, and `RAST_PARAM`, `RAST_MODE` bit 11 and the formats `pc_setup` and `unindexed` are gone (`draw-calls.md`, step 2). What the text says of them no longer matters.*

*2026-12-22. ATT-06, BLD-09 (part 1), TEX-26 (part 2), TEX-37 (part 3). Agreed with the user the same day. All three are
built and on the board since that day.*

## What there is today

| | |
| --- | --- |
| A vertex's colour | Red, green, blue, 8 bits each, linear on the screen. Without shading every pixel has `RAST_COLOR` |
| What becomes of it | One thing, fixed: the texture's colour is multiplied by it (TEX-24), after two textures have been combined (TEX-35) |
| A pixel's alpha | The constant alpha times the first texture's. Nothing of the vertices |

So a vertex colour can only darken a texture, and a thing can only fade as a whole or by its texture.

## The three parts

| Part | | For |
| --- | --- | --- |
| **1. Vertex alpha** | The vertices' colour gets an alpha, a factor of the pixel's alpha | Smoke, trails, soft edges, fading with the distance |
| **2. The colour combine mode** | How the texture is combined with the vertex colour | Light brighter than the texture, highlights, a flash, a logo on paint |
| **3. Two more texture combine modes** | The two textures mixed by an alpha | One ground turning into another, a decal over a wall |

They are built in this order, each in the model and the library first, then in the FPGA. Part 1 is placed and on the board before the
hardware of part 2 is begun.

## What a program sees

| Register | Bits | | Part |
| --- | --- | --- | --- |
| `RAST_MODE` +0x0C | 12 | Vertex alpha: the vertices' colours have an alpha. Counts only with shading (bit 2) and triangle setup | 1 |
| `RAST_COMBINE` +0x84, new | 2:0 | The colour combine mode, below. 0 is what happens today | 2 |
| | 4 | The first texture's alpha is left out of the pixel's alpha | 2 |
| | 5 | The vertices' alpha is left out of the pixel's alpha | 2 |
| `RAST_TEX2_SIZE` +0x7C | 16:14 | The combine mode of the two textures: bit 16 is new, 4 and 5 below | 3 |
| `RAST_CAPS` +0x68 | 11 | The design has part 1 | 1 |
| | 12 | The design has part 2: `RAST_COMBINE` | 2 |
| | 13 | The design has part 3 | 3 |

**The version stays 2.** All these bits are "not kept, reads 0" now, and with them at 0 every triangle is drawn as today.

**A vertex does not grow.** Alpha is the upper half of the word that has blue in its lower half (word 4 of a vertex, words 26, 28, 30 of a
list). That half was not looked at, and the library sends 0 in it. This is why vertex alpha has a mode bit of its own: turned on by shading
alone, every program there is would draw with an alpha of 0.

**It needs shading.** For alpha alone the vertices are white. So there are no new vertex combinations: VTX-02, 04, 06, 08 and 10 can have it.

**Not in `pc_setup`.** That format is obsolete, and alpha's gradients would be six words more in its list. A pixel there has a vertex
alpha of 255. The library refuses such a triangle: it would be drawn opaque without a word.

## The arithmetic

255 stands for 1 everywhere, and both ends are exact.

### A pixel's alpha

    own   = (constant alpha * (vertices' alpha + 1)) >> 8
    alpha = (own * (texture alpha + 1)) >> 8                  without texture: own

With any two of the three at 255 it is the third exactly. The constant alpha stays a factor, and does not give way to the vertices' as
`RAST_COLOR` does to their colour: so a cloud of smoke with an alpha at each vertex still fades as a whole by one register. The alpha test
and blending take the result as they do now. The vertices' alpha is interpolated as red, green and blue are, to the nearest whole number.

In the premultiplied blend mode (BLD-16) the alpha only says how much of what is there shows through. To fade such a thing, the
vertices' colour has to be darker by as much.

### The colour combine mode (part 2)

`t` is the texture's part, or the two textures' together; `c` the vertex colour's, or `RAST_COLOR`'s; `a` the first texture's alpha.

| | Mode | |
| --- | --- | --- |
| 0 | modulate | `(t * (c + 1)) >> 8`, as today |
| 1 | modulate 2x | `min(255, (t * (c + 1)) >> 7)` |
| 2 | add | `min(255, t + c)` |
| 3 | add signed | `t + c - 128`, stopped at 0 and 255 |
| 4 | decal | `c + (((t - c) * (a + (a >> 7))) >> 8)` |

0 to 3 are the four of the two textures, with the same numbers. Decal shows the texture where it is opaque and the vertex colour where it
is not; with it the texture's alpha is usually left out of the pixel's alpha (bit 4), or the paint round the logo would be transparent. (The library
does that unless it is told not to.) 5 to 7 are decal too: bit 2 alone says it. Without
texture there is nothing to combine, and the colour is the vertices' in every mode.

### Two textures mixed by an alpha (part 3)

| | Mode | |
| --- | --- | --- |
| 4 | mix by the vertices' alpha | `first + (((second - first) * w) >> 8)`, `w = v + (v >> 7)` of the vertices' alpha `v` |
| 5 | mix by the second texture's alpha | the same with the second texture's alpha |

An alpha of 0 is the first texture and 255 the second, exactly; it is the sum that the blend unit and the fog use. In mode 4 the vertices'
alpha says how much of the second texture there is. Whether it *also* makes the pixel transparent is the program's choice, bit 5 of
`RAST_COMBINE`: for a ground that is drawn opaque it does not matter.

What the two leave open, said here so that model and hardware agree:

- **6 and 7 are 4 and 5.** Bit 16 alone says "mix", and bit 14 by which alpha.
- **Where there is no alpha it is 255,** and only the second texture shows: in mode 4 a triangle without vertex alpha (and any in `pc_setup`), in mode 5 a
  second texture in `RGB565`. The library draws it and does not refuse.
- **Mode 4 goes by the vertices' alpha alone:** without the constant alpha, and bit 5 of `RAST_COMBINE` does not change it.
- **The texture's alpha stays the first one's** in both modes, for the pixel's alpha and for decal.
- **A design without the mix** drops bit 16 and draws modulate for 4 and modulate 2x for 5. A program asks `RAST_CAPS` bit 13 first.

![Two textures mixed, on the model](../hist/2026-12-22-two-textures-mixed-model.png)

From the reference model; the board's picture is the same, every pixel. Above: grass and sand, mixed by an alpha at the corners of 24 squares. Below: moss on bricks by the moss's own alpha, and the same two
as "modulate".

## In the hardware

### Part 1

- **Primitive assembly:** nothing. It copies the whole word already.
- **Attribute setup:** one attribute more, between blue and red: red's results go where the colours were sent, so red stays the last that
  is read. Its six words go to places 74 to 79, beyond any list. Six clocks a triangle more, only with vertex alpha on.
- **The engine:** one interpolator more. A pixel's own colour is 32 bits wide in place of 24, in the delay line, the queue and the stages down to
  the alpha product.
- **The alpha product:** constant times vertices' is a product of its own, taken while the pixel waits for its texels, with a register on
  either side. One multiplier more, and no stage more.

Built so, on 2026-12-22. What it came to, synthesised beside the design before: 1 multiplier, 110 LUTs, 235 flip-flops and 1 block RAM (the
pixel queue, 4 in place of 3). 14 of 16 placements meet 83.33 MHz, as before (82.75 to 93.62, middle 88.4), and no slowest path is in what is new. 6 clocks a
triangle more, measured in simulation, and none a pixel.

![Vertex alpha on the board](../hist/2026-12-22-vertex-alpha-smoke.png)

On the board: a cloud of 90 triangles whose alpha goes to 0 at the rim; the same cloud with a constant alpha of 110; a glow, added; and a
textured strip that fades out to the right. Every pixel is the model's.

### Parts 2 and 3

- **No multiplier more.** Every mode is `base + term * weight`, as in the blend unit: the operands are chosen in front of the multiplier
  that is there. (`two-textures.md` expected about three more for the mix.)
- **One or two stages more** in the pixel pipeline: the choice of the operands, with the subtraction, gets a stage of its own. A pixel costs no
  more clocks; a triangle one or two.

Part 2, as built on 2026-12-22: every mode is one sum, `base + term * weight / 256`, stopped at 0 and 255.

| | Term | Weight | Base |
| --- | --- | --- | --- |
| modulate; modulate 2x (twice the product) | t | c + 1 | 0 |
| add | t | 256 | c |
| add signed | t | 256 | c - 128 |
| decal | t - c | a, 0 to 256 | c |
| without texture | any | 0 | c |

One stage more (44), for the choice of the three; behind the product there is the sum and nothing to choose but the factor 2. No multiplier and no
block RAM more; about 100 LUTs and 110 flip-flops. 16 of 16 placements meet 83.33 MHz (84.18 to 92.61, middle 88.9), where 14 did before, and no
register of the three stages is among the 20 slowest in any of them. No mode costs a clock a pixel more. The light map corridor takes 250,228 clocks
on the board; with part 1's design it took 249,889.

![The colour combine modes on the board](../hist/2026-12-22-colour-combine-modes.png)

On the board: bricks with a vertex colour from black at the left to white at the right. Above: modulate, modulate 2x. In the middle: add, add signed. Below: a
logo with alpha on blue paint, as decal and as modulate; and on red paint as decal, fading out by the vertices' alpha, which the last one leaves out. Every
pixel is the model's.

Part 3, as built on 2026-12-22: the same kind of sum for the two textures, `f` the first one's part and `s` the second's.

| | Term | Weight | Base |
| --- | --- | --- | --- |
| modulate; modulate 2x (twice the product) | f | s + 1 | 0 |
| add | s | 256 | f |
| add signed | s | 256 | f - 128 |
| mix | s - f | the alpha, 0 to 256 | f |
| one texture | any | 0 | its own |

One stage more (45): the choice, the product and the sum, where there were the product and a choice among four results. No multiplier and no block RAM more; 60
LUTs and 130 flip-flops. 14 of 16 placements meet 83.33 MHz (80.33 to 95.50, middle 88.8); the slowest paths of the two that do not are in the blitter and in the
blend unit, and no register of the new stages is among the 20 slowest in any. No clock a pixel more than for the product of two textures.

### The risk

**Timing.** The colour's product was the design's slowest path twice, each time because something was chosen in the same clock (stage 36,
and stages 34 and 35 for two textures). So: the choice, the product and the sum each in a stage. 14 of 16 placements meet the clock now.

## Decided

1. **All three parts,** in this order.
2. **Vertex alpha needs shading.**
3. **Colour and alpha stay linear on the screen for now.** Perspective-correct colour and alpha (ATT-07) come right after this. Until then a
   mix by the vertices' alpha moves over large triangles seen at an angle.
4. **`pc_setup` has no vertex alpha.**

Changed when part 2 was begun: a capability bit for each part. With one for both, a design with part 2 alone would have said that it has
part 3. And bit 5 of `RAST_COMBINE` comes with part 2, so that the register is whole from the start.

Not asked, chosen here: the mode bit; the constant alpha as a factor beside the vertices'; the two bits that leave an alpha out.

## The order of the work

1. This design. Done.
2. Part 1 in the reference model and the library. Done.
3. Part 1 in the FPGA against the model, 16 placements, the board. Done.
4. Part 2 the same way: model and library, FPGA, board. Done.
5. Part 3 the same way: model and library, FPGA, board. Done.
6. Then ATT-07 (`perspective-colour.md`). Done.
