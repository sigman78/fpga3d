# Stepped values worked out in the FPGA: design

*2026-12-20. A plan, written before any model or hardware. Third of the four steps towards
sending triangles as corners (`plan.md`). Nothing of it is built. Four things in it are the
user's to decide and are marked so; each has a recommendation.*

Stage 2 (`edges-in-fpga.md`) took the rows and edges off the line: a triangle's list begins
with its three corners' x and y. What still goes over the line ready-made is every stepped
value: depth, red, green, blue, and the texture's two or three numbers, each as six words
(where it starts, what is added per row, what per pixel). In this stage the PC sends each
value as it is at the three corners, and the FPGA works the six words out.

## What it is for

Two things, and the second is the larger.

**Fewer bytes, some.** A list of 5 bytes and 2 a word:

    list                                      now (corners)      with this stage
    depth only                                12 words, 29 bytes    9 words, 23 bytes
    shaded                                    30 words, 65 bytes   15 words, 35 bytes
    shaded, textured, perspective, levels     49 words, 103 bytes  34 words, 73 bytes

Depth goes from six words to three, colour from eighteen to six. The texture's numbers do
not get shorter: they are 32 bits each at a corner as they are 32 bits in a start word now
(three corners, two words: the same six words a value). On the line at 3 Mbaud the last row
is 2,913 triangles a second now and would be 4,110.

**A corner becomes a thing of its own.** After this stage a triangle is three times "x, y,
depth, colour, texture" and one word for the level: 11 words a corner with everything on.
That is what stage 4 needs: a triangle that shares two corners with the one before sends
one corner, 11 or 12 words, 29 bytes, about 10,000 triangles a second on the line. With
ready-made steps nothing can be shared, since every triangle has its own.

## Decided before this step

- **The values stay stepped** (user, 2026-12-20): the engine is not touched. This stage
  makes the same six words a value that the PC makes now, and hands them to the same engine.
- **The rule for precision** (user, 2026-12-20): a stepped value's words within 1 in the
  last bit of the exact ones; nothing promised for triangles thinner than a pixel.
- **Plain divisions, not one reciprocal** (`sim/models/setup_study.py`, measured): dividing
  each word by the area gives the exact words for depth and colour; a reciprocal of the area
  to 32 bits gives depth words up to 3 off, outside the rule.

## What changes for the PC

A mode bit, "values at corners" (bit 12 of `RAST_MODE`), which goes with bit 11. With it
the list is:

    0..5      x and y of the three corners, top to bottom            (as in stage 2)
    then      depth at the top, the middle, the bottom corner        3 words, 0 to 65535
    shading   red and green in one word, blue in the next, a corner  6 words, 8 bits a colour
    texture   u and v at each corner, 32 bits each, 16.16            12 words
     or, in perspective: S, T and Q at each corner, 32 bits each     18 words
    levels    the level's base                                       1 word, the PC's as now

The PC still sorts the corners by y, still divides u and v by the distance for S, T and Q,
and still works the level's word out (one logarithm a triangle, cheap on a PC and awkward
in an FPGA). It no longer works out areas, slopes or start values: its set-up shrinks to
rounding and packing.

## The arithmetic

It is the study's "fixed" way: corner values as whole numbers of 1/65536, everything after
that whole numbers of a known size. With a, b, c the corners (sixteenths of a pixel) and
va, vb, vc a value at them:

    area   = (b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y)      (the edges' set-up has it)
    across = (vb - va) * (c.y - a.y) - (vc - va) * (b.y - a.y)
    down   = (vc - va) * (b.x - a.x) - (vb - va) * (c.x - a.x)
           (all three with their signs changed if area is below 0)

    per pixel = round(16 * across / area)
    per row   = round(16 * down / area) + step * per pixel             (step: the long edge's)
    start     = round(va + (across * dx + down * dy) / area + bias)
                dx, dy: from corner a to the centre of the first pixel (the long edge's x in
                the first row; the edges' set-up has both), bias half a unit for depth and
                colour

Each "round" is one division by the area. So a value costs six multiplications and three
divisions; a triangle with everything on has seven values.

**Sizes**, measured on 20,000 triangles around a screen and 20,000 over the whole range:

    area                 25 bits around a screen, 32 over the whole range
    a step's dividend    50 and 53 bits
    a start's dividend   58 and 65 bits
    a quotient           up to 39 and 47 bits, with its sign

**The quotients do not fit 32 bits, and that must stay right.** Of the test's values around
a screen, 2.5% have a word whose quotient is outside 32 bits (14% over the whole range).
These are steep values on narrow triangles. Today's words wrap around for them, and the
picture is right all the same where it can be: "per row" is the sum of two large numbers
that wrap and nearly cancel. So the FPGA must give the low 32 bits of the true quotient, not
a clamped number and not "nothing drawn". That fixes the divider's size: it works the whole
quotient out, up to 66 bits, and the low 32 are kept. The divider of stage 2 does that at
any size (`div_serial`, proved at 64 by 32 bits; here about 67 by 34).

## How precise: the rule read for corner values *(the user's to decide)*

The rule says "within 1 in the last bit of the exact ones". Exact for what input? Today the
PC rounds once, at the end. After this stage it rounds a value at each corner to what the
list carries, and the FPGA is exact from there.

- Depth and colour are whole numbers at the corners already: nothing changes. The study's
  fixed way gave the exact words for both, with no word off, on 4,000 triangles of each set.
- The texture's S, T, Q (or u, v) are rounded to 1/65536 at each corner. Against the plane
  through the values *before* that rounding, start and step words were up to 15 off in the
  study. Against the plane through the values *as sent* they are exact.

**Recommended reading: "exact" means exact for the corner values as the list carries them.**
The corner's rounding is the same grain as today's start word (1/65536 of what is stepped),
so a texture sits as exactly at a corner as it does at a triangle's first pixel now. The
alternative, more bits a corner for the texture, costs words on the line.

## The hardware

- **`rast_values`** (new): one value after another, each as the sums above, on one
  multiplier (a few of the chip's blocks: the products are up to 53 by 17 bits) and one
  wide `div_serial`. It writes six words a value into the list's places 19 and on, the way
  `rast_setup` writes words 0 to 18.
- **`rast_setup`**: gives what it already has to the new module: the area with its sign,
  and the long edge's x and step in the first row.
- **`rast_regs`**: bit 12; with it the list has the corner values in places of their own,
  and the last word starts the edges' set-up and then the values'.
- **`rast_engine`**, the steppers, the pixels' path: unchanged.

**Time**, estimated: a division of about 67 clocks, three a value, and the multiplications:
about 230 clocks a value, 1,600 for seven, on top of the edges' 150. That is 21 microseconds
a triangle. The new list takes 20,300 clocks to come in over the line (73 bytes), so the
set-up is done long before the next triangle is there. In the demo (11.8 triangles a frame)
the FPGA would be busy about 0.25 ms more a frame, of 16.7.

**Size**, estimated: 600 to 900 flip-flops, three to five multiplier blocks. Stage 2's
estimate was low by a third (300 flip-flops said, 436 built), so the upper number is the
one to plan with.

## How it will be checked

- **The model defines it** (`value_words` beside `corner_words`): the arithmetic above in
  whole numbers. Tested against the exact reference (`Whole` in the study) on the corner
  values as sent: the same words. The library sends the new list; every model test runs
  the third way too.
- **The divider** proved at its new size (the proof does not depend on the size).
- **`rast_values`** against the model, word for word, as `rast_setup` was; deliberate
  faults, counted.
- **The rasteriser's and the system's tests** a third time with values at corners.
- **Timing** over eight placements; `busy` from a flip-flop from the start this time.
- **On the board**: the check all three ways, the demo, triangles a second.

## The order of work

1. Model and library: the new list in Python, `value_words`, tests three ways. No hardware.
2. `rast_values` with its test against the model (and the divider's proof at its size).
3. Wiring: `rast_regs`, the mode bit, the rasteriser's and the system's tests.
4. Timing, bitstream, board, measurements.

Each is a step of its own with a walk through the code, as before.

## For the user to decide

1. **The rule's reading** (above). Recommended: exact for the corner values as sent.
2. **Colour at a corner: 8 bits a colour, two words a corner.** That is what the library
   takes today (0 to 255). The alternative, 16 bits a colour and three words a corner, is
   simpler to unpack and costs three words a triangle more. Recommended: 8 bits, packed.
3. **All values in one go, or depth and colour first.** Depth and colour are the simple
   ones (whole numbers, exact today) and give most of the bytes saved; the texture's values
   need the same hardware at full width and save no bytes by themselves, but stage 4 needs
   them at the corners too. Recommended: all in one go, since the module is the same and
   only the widths differ.
4. **The level's word stays the PC's.** Recommended: yes, for this stage; with shared
   corners in stage 4 it is still one word a triangle.

## What this does not do

- No shared corners yet: three whole corners a triangle. Stage 4.
- The PC still sorts corners and still divides by the distance for perspective.
- Nothing for triangles thinner than a pixel beyond what holds now: their words wrap as
  today's do.
