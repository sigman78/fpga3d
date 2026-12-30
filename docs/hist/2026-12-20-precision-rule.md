# A rule for precision, and one division taken from the C++ player

*2026-12-20 · PC library, test and documents; no change to the FPGA · `sw/host/raster.py`*

Two things in one step. A rule that says how precise a triangle's parameter words have to be,
whoever makes them. And a three-line change to the library's start value, found by comparing
it with the C++ player's setup, after which the library gives the exact words for every one
of 200,000 triangles, the degenerate ones included.

## The decisions

The user pointed at the C++ demo player's `encode()` (`src/commands.cpp` of [vgafpga-demo](https://github.com/sigman78/vgafpga-demo)) and
asked whether its way of calculating was a way to simplify the math further; they took it to
do without 64-bit floating point and were not sure it was precise to the bit. Then asked what
the study's "extreme" triangles are, whether it would be all right for them to diverge, and
what graphics hardware does. Then: *"lets port one-division start val to raster.py and follow
advises on precision - edge exact, interpolated values within last bit of reference, no
guarantee for super thin tris"*.

Mine: what "thin" means (a triangle's height over its longest side is under one pixel), and
that the test asks for more than the rule: 1 triangle in 1000 may differ from the exact words
at all. The library differs in none today, and a change that rounds the wrong way would be
within the rule's "1 in the last bit" in every word.

## The rule

- The edge parameter words are exact, always. Which pixels a triangle has does not depend on
  how anything was rounded.
- An interpolant's words (start, per row, per pixel) are within 1 in the last bit of their
  16.16 form of the exact ones.
- For a triangle thinner than a pixel, nothing is promised about the interpolants.

"Exact" is the arithmetic in whole numbers of any size (`sim/models/setup_study.py`, class
`Whole`). The rule is in the library's header, in `docs/design.md`, and the test
`test_setup_keeps_to_the_rule_of_precision` holds the library to it.

Why the third line costs nothing: an attribute's gradient is a difference divided by the
triangle's area. A sliver's area is next to nothing, so its gradients are huge and turn on
the last bit of the division; a quarter of the study's extreme values do not fit their 32
bits even when worked out exactly, and wrap around. But a sliver has a few pixels or none,
and its gradient is applied over part of a pixel only.

What graphics hardware does (from general knowledge, not looked up for this): the same split.
Which pixels is laid down to the last bit: positions in fixed point with a few bits below the
pixel, and a rule for centres on an edge, so that neighbours share no pixel and leave none
out. The values in the pixels are held to a tolerance; two makers' chips do not give the same
picture bit for bit.

## The player's setup, measured

The player's source, compiled as it is with a small harness, against the exact words:

| | Around a screen | Extreme |
| --- | --- | --- |
| the player as written | 40,000 of 40,000 the same | 40,000 of 40,000 |
| the player, every `double` made `float` | 2 of 40,000 | 2 of 40,000 |
| the Python library before this step | 40,000 of 40,000 | 39,993 of 40,000 |
| the library with the player's start value | 40,000 of 40,000 | 40,000 of 40,000 |

(Triangles with depth, colours, texture in perspective and mip levels. 5,000 more of each
kind in each of five mixes of features: the player the same as exact in all 50,000.)

- The player does not do without 64-bit floating point: every number it works with is a
  `double`; only the vertices come in as `float`. With `float` throughout, interpolants are
  off by up to 1.9 million last bits, about 30 whole units. As the study had it: 24 bits of
  mantissa are not enough for interpolants of 32 bits.
- It is precise to the bit, and more so than the library was. The one difference that counts
  is the value at the first pixel:

      the library:   value + (across / area) * way_x + (down / area) * way_y
      the player:    value + (across * way_x + down * way_y) / area

  The same thing on paper. In the first, what each division rounds off is multiplied by the
  way from the vertex to the first pixel, which for a triangle that is thousands of pixels
  wide and two high is long. In the second the division comes last.

## What changed

`Plane` keeps the two sums before the division (`across`, `down`) and the area, and `words`
weighs the way to the first pixel before dividing. The hunt of `setup_study.py`, 100,000
triangles of each kind: before, 0 and 20 with a word that differs; now 0 and 0. The time is
the same, 17.8 microseconds a triangle.

Not taken from the player: its one loop over seven attributes (shorter than the library's
object for each attribute, the same arithmetic), and its doing without a rule for a texture
that stands still on a triangle. There its LOD base is about -930 where the library and the
exact way have 0x8000; both come to the largest mip level, since the LOD is held at 0 from
below.

## Checks

- The test: 13,972 triangles held to the rule, 1,978 thin ones (edges only), none differs.
- Eleven deliberate faults in the library, one at a time: all stopped by the rule's test,
  two of them by nothing else (a gradient cut off instead of rounded; Q cut off).
- `make check`: lint clean, the 57 tests that read the library pass, no proof reads it. The
  full run with `FRESH=1` has not been made.
- The board (design unchanged, no reload): triangle check with seed 4 and on the screen, ok;
  the demo, 300 frames, 59.5 a second.

## What went wrong

- The test's own line "did it see enough of both kinds" had a number I had guessed (14,000;
  there were 13,972), so the test failed on the unchanged library, and I ran the eleven
  faults before looking: eleven "stopped" that meant nothing. Number corrected, the test
  seen to pass on the clean library, faults run again.
- The test first fell over on triangles without pixels (no words at all, on both sides).

## Asked alongside: weights for each pixel instead of gradients?

The user asked whether the attributes could be worked out for each pixel from the three
vertices with weights (barycentric), as graphics chips do now, instead of interpolated by
gradients. Not built; the answer given:

- It is not too heavy for this FPGA, but it is heavy for what it would buy. Interpolating by
  gradients is one addition an attribute a pixel. Weights are two multiplications an
  attribute a pixel: for depth, three colours, S, T and Q, fourteen multipliers of about 32
  by 20 bits working every clock, some 40 to 56 of the chip's 156 multiplier blocks (the
  design uses 12 now), each wanting two or three clocks of pipeline at 83 MHz.
- What it buys: no error that adds up along a row, so narrower numbers would do (that is
  why chips get by with 32-bit floating point), and a setup with no gradients to work out.
  But the setup is done once a triangle, where one multiplier used twenty times over is
  cheap; the pixels are where the clock is.

## Angles for a write-up

- Two programs that agree on paper and differ in where the division stands.
- "It doesn't use doubles", measured: it does, and without them it is off by 30 units.
- A rule that gives up exactly the triangles nobody can see.
- A test stricter than its rule, and why.
- Eleven faults "caught" by a test that was failing anyway.
