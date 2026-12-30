# Attribute setup with a reciprocal: a study before any work

*2026-12-21. A study in Python (`sim/models/recip_study.py`, deleted on 2026-12-30, still in commit `7cab9b1`). Nothing in the design changed.*

## The question

Attribute setup divides three times for each attribute, one quotient bit a clock, 70 clocks a
division: 1,470 of the 2,014 clocks of setup for a triangle with everything on. The user asked
whether that precision is unrealistic, whether the divisions can become multiplications by a
reciprocal, and what the precision means in practice: "is it depth and some pixels would be
drawn over the others?" And: "do study before commiting to work".

`setup_study.py` had looked at a reciprocal on 4,000 triangles, against the exact words. This
study compares with the words of the design as built, on more triangles, and at the pixels.

## What was compared

The reference is `fixed` of `setup_study.py`. It was checked first to be today's hardware:
42,000 values, all the same as `attr_setup_words` of the model.

- `recip R`: one reciprocal of the area, R bits and one more; a word is the whole dividend (53
  bits for a gradient, 66 for a start value) times that, rounded.
- `r R n N`: the same with the dividend cut to its upper N bits, an N by R + 1 bit
  multiplication.

## Words

100,000 random triangles around a 320 x 240 screen, each with depth, colours and a texture in
perspective. Largest difference of a word from today's, in its last bit (2**-16), over values
whose gradient fits 32 bits:

| Way | Triangles with today's words | Depth | Colour | Texture |
| --- | --- | --- | --- | --- |
| recip 24 | 21.33 % | 121 | 27 | 94 |
| recip 28 | 76.23 % | 25 | 5 | 54 |
| recip 32 | 97.39 % | 6 | 1 | 7 |
| r 33 n 34 | 98.40 % | 6 | 1 | 7 |
| r 36 n 36 | 99.71 % | 3 | 0 | 2 |
| r 40 n 40 | 99.99 % | 1 | 0 | 1 |
| recip 50 | 100.00 % | 0 | 0 | 1 |

100,000 extreme ones (huge, slivers, tiny, nearly flat) give the same order: `r 33 n 34` up to
10, `r 36 n 36` up to 8, `r 40 n 40` up to 2. A 32-bit reciprocal has texture words up to
1,230 off there; with 33 bits and more that is gone.

Values whose gradient does not fit 32 bits (a triangle thinner than a pixel; 1,784 of 700,000
around the screen) wrap around today and come out different with any reciprocal. Nothing is
promised for those; the model would define them by doing the same arithmetic as the hardware.

## Pixels

Every pixel of 3,945 triangles around the screen: 36,953,427 pixels, three colour parts each;
the texture coordinates at 189,121 of them, divided as the hardware does it
(`raster_model.perspective`).

| Way | Pixels with another depth (16 bits) | By | Colour parts that differ | Texture coordinates that differ |
| --- | --- | --- | --- | --- |
| recip 24 | 15,559: one in 2,375 | 1 step | 263 | 66 |
| recip 28 | 1,074: one in 34,407 | 1 step | 17 | 5 |
| recip 32 | 124: one in 298,012 | 1 step | 0 | 0 |
| r 33 n 34 | 25: one in 1,478,137 | 1 step | 0 | 0 |
| r 36 n 36 | 3: one in 12,317,809 | 1 step | 0 | 0 |
| r 40 n 40 | 0 | | 0 | 0 |

So in practice the precision is about depth only, and it is one depth step (1 of 65,536) at a
rare pixel. Colours and texture coordinates do not see it from 32 bits on: a colour is cut to
8 bits and a texture coordinate goes through the per-pixel division, which keeps 15 bits of Q.

## Pictures

Nine scenes drawn on the model each way and compared with today's, 691,200 pixels: three
frames of the demo, four scenes of 60 random triangles, and two scenes of 24 pairs of
triangles in nearly one plane (the second of a pair up to 3 depth steps from the first at each
vertex, one red, one blue), where which triangle a pixel shows hangs on the last depth step.

| Way | Colour differs | By more than one step of a part | Depth differs |
| --- | --- | --- | --- |
| recip 24 | 10 | 5 | 181 |
| recip 28 | 0 | 0 | 2 |
| recip 32, recip 33, recip 36, recip 40, r 33 n 34, r 36 n 36, r 40 n 40 | 0 | 0 | 0 |

A pixel changes hands only where two surfaces are within one depth step of each other, which
is where they fight for the pixel already. With 24 bits that showed (5 pixels in the two hard
scenes); from 28 bits on it did not.

## What I read from it

- The target was not unrealistic: 24 bits visibly is not enough, and the words are 32 bits
  wide for a reason. The method was: a divider that works through 68 quotient bits to keep 32.
- A reciprocal of 40 bits with the dividend cut to 40 keeps the rule that was agreed on
  2026-12-20 (a word within 1 in its last bit), on every value that fits, of 200,000
  triangles. That is a sample, not a proof.
- 34 or 36 bits break that rule by a few units and draw the same pictures. They are the
  fall-back if a 40-bit multiplication costs timing.
- The edges are not part of this: an edge's x and remainder say which pixels a triangle has,
  and stay exact.

## Later the same day: the arithmetic of the design

The design that followed (`attribute-reciprocal.md`) fixes the arithmetic: the area moved left
until its bit 31 is set, a reciprocal of 34 bits of that, the whole dividend times it, moved
right and rounded (way `design` in the study; it is `recip 33` but for areas that are a power
of two). Measured for exactly that: each of a value's three quotients is within 1 of the exact
one on 1.2 million values (it differs at all for 0.04 to 0.08 % of them around the screen);
25 pixels of 37 million with another depth, by one step; the nine scenes as today's.

One thing the first tables hid: the per-row word is a quotient plus the long edge's step
times "per pixel", so where "per pixel" is off by 1 that word is off by the step. The 1,230 of
a 32-bit reciprocal on extreme triangles was that, not a quotient 1,230 off.

## Not looked at

- Hardware: no multiplier, no count of clocks or logic, no timing. The estimate of 400 to 500
  clocks for attribute setup with the present one-at-a-time structure is not measured.
- How the reciprocal is made (the study takes the exact one, rounded down), and the LOD base.
- The hard scenes were not checked to show both colours of a pair; that recip 24 changes
  pixels in them says they are sensitive, not how sensitive.

## Angles for a write-up

- "Precise to the last bit" has a price in clocks and a meaning in pixels, and the two were
  never set side by side until someone asked what the precision is for.
- The yardstick that settled it: not words, but pixels with another depth, one in 12 million.
