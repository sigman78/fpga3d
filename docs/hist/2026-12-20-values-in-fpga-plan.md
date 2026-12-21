# Attribute setup in the FPGA: the plan

*2026-12-20 · a design document, nothing built · `docs/attribute-setup.md`*

## The decision

The user's: "Proceed with stage 3 when done" (stage 2, edge setup, was on the board an
hour before). As with stage 2, the arithmetic and the list are written down first; four
choices in the document are the user's and are open: how the rule of precision reads for
attributes rounded at the vertices, how colour is packed, whether all attributes go at
once, and whether the LOD base stays the PC's.

## What the numbers said

- **Bytes**: 103 to 73 for a triangle with everything on (49 to 34 words), 29 to 23 with
  depth only. Smaller than stage 2's cut. The texture coordinates are 32 bits a vertex as
  they are 32 bits a start word now: six words an attribute either way.
- **The larger reason is stage 4**: a vertex becomes 11 words that a triangle can share.
- **Quotients do not fit 32 bits** in 2.5% of the test's values around a screen (10,499 of
  420,000 words), 14% over the whole range; up to 39 and 47 bits. Today's words wrap for
  those, and "per row" comes out right as the sum of two wrapped numbers. So the hardware
  must give the true quotient's low 32 bits: a divider of about 67 by 34 bits and 67
  clocks a division, not the 32 the estimate in stage 2's document had assumed.
- **Sizes**: area 25 and 32 bits, a gradient's dividend 50 and 53, a start's 58 and 65.
- **Time**, estimated: 1,600 clocks for seven attributes. The list takes 20,300 on the
  line.

## What went wrong

- My first draft of the document said the rounding at the vertices "moves a texture by
  less than a ten-thousandth of a texel". For a far vertex in perspective that is not so
  (the interpolant is u times a small q). Taken out; what stays is what is known: the
  grain is that of today's start word.

## Angles for a write-up

- Why clamping would be wrong: two wrapped numbers that cancel.
- A saving that is small by itself and is the condition for the next one.
