# Whole triangles, a colour per vertex, and dithering

*2026-12-19 · Phase 6, part 1 · follows [first triangles](2026-12-19-first-triangles.md)*

The solids on the monitor are now lit by a lamp: the light is worked out at each vertex on the
PC, and the FPGA fills in between. The icosahedron looks like a ball with soft edges. Getting
there meant changing what a "triangle" is to the hardware first, and that change paid for the
rest: a shaded triangle now takes about as many bytes as an unshaded one did yesterday.

## Why the trapezoids went

Yesterday the PC cut each triangle into two trapezoids and sent each one whole: two edges, and
the depth's start and gradients. That was the simplest thing for the hardware. It was also
wasteful, and it was about to get worse. Depth changes evenly across a triangle (it lies on a
plane), and so will every attribute still to come: red, green, blue, texture coordinates. The
gradients of a plane are the same in both halves of a triangle. Sending them twice, for four or
six attributes, would have been most of the bytes on a serial line that is already the
bottleneck.

| | Words | Bytes on the line |
| --- | --- | --- |
| Two trapezoids, depth only (yesterday) | 2 × 19 | 86 |
| Two trapezoids with depth and colour (not built) | 2 × 37 | 158 |
| One triangle, depth only | 25 | 55 |
| One triangle with depth and colour | 43 | 91 |

## The trick: always start at the same edge

Sort a triangle's vertices from top to bottom. One edge goes all the way from the top vertex to
the bottom one: the long edge. The other two are on its other side, one after the other.

Now walk every row *starting at the long edge*. If the long edge is the left one, walk to the
right; if it is the right one, walk to the left. Then the first pixel of every row lies along
one straight line, and from one row to the next it moves by the same amount: one row down, and
`step` pixels sideways, where `step` is the whole part of the long edge's slope. So an
attribute at a row's first pixel changes by the same amount every row,

```
per_row = (plane's gradient per row) + step × (plane's gradient per pixel)
```

and a single number does for the whole triangle. Yesterday's exact edge stepping fits in neatly:
when the edge's remainder overflows and gives it one extra pixel, the attribute takes one extra
`per_pixel`. Walking to the left subtracts `per_pixel` instead of adding it. That is all of
`rtl/rast/rast_attr.sv`, 20 lines, and there is one of it for each attribute.

The short edge only says where a row ends. When its rows are used up, the hardware loads the
second short edge into the same edge stepper (one clock) and carries on. The vertex in the
middle costs nothing else: no attribute is restarted there.

A detail that needed care is which pixel is "the first" when walking to the left. An edge's x
is the first pixel whose centre is at or right of the edge. With the long edge on the left the
row is `x_long .. x_short - 1`; with it on the right the row is `x_long - 1` down to `x_short`.
Getting that one-off wrong gives a picture that looks fine and fails the "every pixel exactly
once" test at once, which is what that test is for.

## Colour

Red, green and blue are interpolated like the depth, with 8 whole bits and 16 fraction bits. Two
things carried over from depth unchanged:

- **Half a unit up.** The gradients are rounded to 1/65536, so after a thousand pixels a value
  that should be exactly 0 can be a hair below, which would wrap round to 255: a black corner
  with white sparks. Starting half a unit up prevents that and makes the cut-off round to
  nearest. (How much can the error be? At most about 10,000 steps of half a 65536th each: under
  0.08.)
- **Wrap-around arithmetic.** The hardware keeps 24 bits for a colour, the model 32. They agree,
  because the low bits of a sum never depend on the high ones. Outside the triangle the values
  may go anywhere; nothing is drawn there.

A triangle of one colour takes the same path with its colour from a register, so there is one
pixel pipeline and not two.

## Dithering

The memory has 5 bits of red, 6 of green, 5 of blue. A slope from dark to light across a face
has at most 32 steps of red, and the eye finds the borders between them at once.

So before the lower bits are cut off, every pixel gets a small number added that depends only
on *where it is*: a 4×4 pattern of the numbers 0 to 15, laid out so that neighbours are far
apart in value. A pixel goes up to the next step if its lost bits plus the pattern's number
(halved for red and blue, quartered for green) carry over. A colour 3/8 of the way between two
of the memory's steps then goes up in exactly 6 of every 16 pixels, and from a little distance
that is the colour that was asked for.

```
 0  8  2 10
12  4 14  6
 3 11  1  9
15  7 13  5
```

The test for it is a pleasant one, because the property is exact: fill an area with one 8-bit
level; in every 4×4 square the sum of the 16 stored values times 8 must equal 16 times the
level. It holds for all 256 levels (except at the very top, where there is no next step to go
up to, and the value simply stays).

## What the checks found

- **Model and PC-side setup** (no hardware): the tests from yesterday, extended to colours, all
  passed on the first run with the new format. The colour test compares every pixel of 300
  random triangles with the plane through the vertices, in exact fractions.
- **The hardware** matched the model in 12 of 13 tests on its first run. The thirteenth was a
  pixel count I had worked out in my head and got wrong, again. (Yesterday: twice. A count in a
  test should be computed, not remembered.)
- **Mutation tests**: 123 bugs injected, into copies. 120 were caught. The three that got
  through were all in the *model's own* tests, and all three are instructive:
  - A flat triangle after a shaded one was never drawn (each test started afresh), so "the
    library forgets to turn shading off" went unnoticed.
  - Dithering was never applied to a one-colour triangle. Without dithering, expanding 5 bits
    to 8 by repeating the upper bits or by padding with zeros gives the same picture.
  - One wrong number in the dither pattern. The "average is exact" test above cannot see it:
    it changes the result at only 32 of the 256 levels, none of which was among the seven the
    test used, and any rearrangement of the pattern passes it at all levels. The pattern is now
    built a second way in the test (from the 2×2 pattern, as the textbooks do) and compared
    pixel by pixel at all 256 levels.

  The hardware tests caught the same three bugs in the hardware, because they compare with the
  model. That is the weak spot of the method: the model is the definition, so nothing checks it
  but its own tests, and those need the same suspicion as everything else.

## A rule that had to be invented

The parameter list is 25 words, or 43 with shading on. What if shading is turned off after 30
words have arrived? Nobody would do that on purpose, but hardware does *something*, and "the
model crashes with an index error" is not a specification. The rule now: the list ends with the
word that makes it long enough for the mode of the moment. One comparison in the hardware
(`>=` for `==`), one in the model, and a test that does it.

## Numbers

- 1.13 clocks per pixel, the same as before: shading and dithering add no clock.
- All eight place-and-route seeds meet 83.3 MHz (88 to 105 MHz), and no slowest path is in the
  rasteriser. 5,484 flip-flops (4,718 before).
- On the board: `raster.py check`, 8 rounds of about 90 random triangles each (flat and shaded,
  dithered or not) with rectangles in between, no difference from the models. Demo with two
  solids: 600 frames in 10.1 s. With three: 39 frames a second. The FPGA is still idle most of
  the time; 16 shaded triangles are 1.5 kB a frame, and the line carries 1.6 kB a frame at 60.

## Angles for a write-up

- *One long edge: why the classic rasterisers walk triangles the way they do, and what it
  saves.*
- *Ordered dithering in ten lines of hardware, and the test that proves its average is exact
  (and the test that was needed as well).*
- *Who tests the reference model? Three bugs the model's own tests missed.*
