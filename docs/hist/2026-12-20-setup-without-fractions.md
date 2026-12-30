# A spike: triangle setup without exact fractions

*2026-12-20 · a study, nothing in the design changed · `sim/models/setup_study.py` (deleted on 2026-12-30, still in commit `7cab9b1`)*

The PC works a triangle's parameter words out with exact fractions: right to the last bit, 150
microseconds a triangle, and numbers up to 98 bits long. The plan on the table is to send
vertices in the classic way (x, y, z, colour, u, v, w for each) and let the FPGA work the
words out. The FPGA cannot have fractions of any size. So before any hardware: can the same
words, or words as good, come out of numbers of a fixed size?

They can. 64-bit floating point gives the exact words. Fixed point, with every number 64 bits
or less, gives pictures that differ from the exact ones in 2 or 3 pixels of 76,800, by one
step of one colour.

## The decisions

The user's, after asking what "whole-number setup" and "edges worked out in the FPGA" mean
and whether triangles could be sent as vertices: *"lets do 1st part - python arithmetic first,
i believe we can make it work using fp or fixp math easily w/o exact long numbers and that
would be fast - try standalone test/spike"*.

Mine: what to compare and against what. The exact words are the reference; but "the same
words" is too strict a test for hardware that starts from vertices rounded to 32 bits, so the
study also measures what matters in the end: how far the value that the hardware would
interpolate to is from the true one, at the triangle's vertices, and how many pixels of a
picture change.

## The ways compared

| Way | What it is |
| --- | --- |
| exact | the library today: fractions |
| whole | the same definitions with whole numbers of any size |
| float | 64-bit floating point |
| float32 | 32-bit floating point (24 bits of mantissa) |
| fixed | each vertex's attributes rounded to 16.16 (as they would be sent), then whole-number arithmetic on those, one division for each word |
| recip R | as fixed, but one division for the whole triangle: 1 / area to R bits, then multiplications |
| r R n N | the same, with what is multiplied cut to its upper N bits first: an N × R multiplication |

The edge parameter words are whole-number arithmetic already and are the same in all of them.

## What came out

4,000 random triangles around a 320 × 240 screen, each with depth, colours and a texture in
perspective. "Word": the largest difference from the exact word, in its last bit. "Value": the
largest error at a vertex of what the words interpolate to, in the same unit; the exact words
have such an error too, from rounding the gradients once, and that is the yardstick.

| Way | Same words | Word: depth | Word: texture | Value: depth | Value: texture |
| --- | --- | --- | --- | --- | --- |
| exact | | | | 242.5 | 279.0 |
| whole | 100% | 0 | 0 | 242.5 | 279.0 |
| float | 100% | 0 | 0 | 242.5 | 279.0 |
| float32 | 0% | 3,288 | 34,636 | 35,008 | 15,537 |
| fixed | 68.6% | 0 | 15 | 242.5 | 278.0 |
| recip 24 | 15.4% | 336 | 394 | 354.4 | 278.0 |
| recip 32 | 67.2% | 3 | 15 | 231.7 | 278.0 |
| recip 40 | 68.6% | 0 | 15 | 242.5 | 278.0 |
| r 32 n 32 | 66.2% | 3 | 16 | 231.7 | 278.0 |
| r 24 n 24 | 3.5% | 910 | 2,779 | 25,459 | 9,388 |

Pictures on the model, pixels of 76,800 that differ from the exact way's (none of them by
more than one step of one colour part):

| Way | Demo, 3 frames | 60 random triangles | 60 more | Depths that differ (the two random scenes) |
| --- | --- | --- | --- | --- |
| whole, float | 0 | 0 | 0 | 0 |
| float32 | 1 | 5 | 15 | 78, 128 |
| fixed, recip 32, recip 40, r 32 n 32 | 0 | 2 | 3 | 0 |
| recip 24 | 0 | 2 | 3 | 8, 22 |
| r 24 n 24 | 0 | 2 | 4 | 25, 57 |

Time in Python, microseconds a triangle, on the demo's 394: exact 156.8, whole 24.0,
float 20.3, fixed 27.6.

What I read from it:

- **64-bit floating point gives the exact words.** All of 100,000 random triangles around
  the screen (6.2 million words); of 100,000 extreme ones (huge, slivers, tiny, nearly flat,
  w up to 4096 times apart), 20 have a word that differs, by 1 in the last bit. At 7.7 times
  the speed. This is the library's fast path, whatever the FPGA does.
- **Fixed point is as good as exact where it counts.** Depth and colour words are the same
  as the exact ones (those vertex attributes are whole numbers; nothing is rounded before the
  division). Texture words differ by up to 15 in the last bit, because S, T and Q are
  rounded to 16.16 at the vertices before the plane is laid through them; the value at the
  vertices is as close to the truth as with the exact words (278 against 279).
- **The sizes it needs:** the area 32 bits, the dividend of a gradient 53, of a start value
  64. One divider of 64 by 32 bits does every word. Exact needs 98. (A later run with other
  extreme triangles had a start value's dividend of 65 bits: these are the largest seen, not
  bounds.)
- **One reciprocal and multiplications do as well, from 32 bits on**, also with the numbers
  cut to 32 bits before multiplying: a 32 × 32 multiplication for each word, one division
  for a triangle. That is floating point with a 32-bit mantissa, in effect.
- **24 bits are not enough**, as fixed point or as 32-bit floating point: the values are
  32 bits wide (Q uses 31 of them), and what is cut off shows as depth errors a hundred
  times the yardstick. The demo's picture hardly shows it (1 pixel); random triangles do.
- For extreme triangles the words of the fixed ways differ from the exact ones by
  thousands (a sliver's gradients are huge and ill-defined), and the value at the vertices is
  still the same as exact's: such a gradient is only ever applied over part of a pixel.

## What went wrong

- **A half and a whole.** Depth and colours get half a unit added (so that cutting the
  fraction off rounds). I passed that as "1" and wrote the formula three times, each time
  for another idea of what 1 meant: the whole-number way was off by 32767 in every depth
  word, on the first run. "whole must give the same words" is in the study for this.
- **The yardstick wrapped around.** The first table gave the exact words an error of
  1,610,612,346 for extreme triangles. The gradient per row is sent as "per row, plus the
  edge's whole pixels times the gradient per pixel", and I took it apart again without the
  32-bit wrap-around that the hardware has.
- **Values left out.** Where a gradient does not fit its 32 bits (a triangle thinner than a
  pixel), the words wrap, in every way including the exact one, and "error at a vertex"
  means nothing. Those are counted and left out of that column: 73 of 28,000 values around
  the screen, 7,738 of 28,000 of the extreme ones. What the hardware should do with such
  triangles is a question the study does not answer.

## What it does not show

- The LOD base (which mip level of the texture) is the PC's in the fixed ways; it
  is a logarithm of the gradients and has not been tried in fixed point.
- The vertices' S, T and Q are still made exactly before they are rounded. Made with
  64-bit floating point they would be the same in nearly all cases (the float way does
  that), but the fixed ways were not run on those.
- No hardware: no divider, no count of clocks or of logic. A 64 by 32 bit division done
  bit by bit is 32 clocks or more a word and 43 words: against the 36,000 clocks it takes
  to receive a triangle now, that is not a worry, but it is not measured.
- Pictures: three frames of the demo and two scenes of 60 triangles.

## What follows

1. The library can use floating point for its setup now: the same words, 7.7 times faster
   (20 against 157 microseconds). Not done here: this is a study. (Done next:
   `2026-12-20-float-setup.md`.)
2. For triangle setup in the FPGA: fixed point with a 32-bit reciprocal of the area and 32 ×
   32 multiplications, or a 64 by 32 divider. Vertex attributes as 16.16 words.

## Angles for a write-up

- "Exact" has a size: 98 bits. And the good-enough version has one too: 64, or 32 × 32.
- Three yardsticks, from strict to what counts: the same words, the same values, the
  same picture.
- The demo is a poor test: 32-bit floating point changes one of its pixels.
- A study whose first run said the reference was wrong by 1.6 billion.
