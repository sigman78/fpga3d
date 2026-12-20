# Corners kept in the FPGA, step 1: the design, the model and the library

*2026-12-20 · Python only, no hardware · `docs/corners-kept.md`, `sim/models/raster_model.py`,
`sw/host/raster.py`*

The last of the four stages towards sending triangles as corners. Until now every triangle
brought its three corners along. Now the FPGA is to keep corners in a memory, and a triangle
is three numbers: lists, strips and fans of triangles, as on any graphics hardware of the
late nineties. This step is the design and its definition in Python.

## The decision

The user's goal for the session: "real tri-list submission including stage 4 to best of
your knowledge". The choices are therefore mine, and the design document gives each with
its reason. The ones that matter:

- **A memory of 256 corners, 16 words each** (4 block RAMs), and triangles by number: a
  number is two bytes on the line, a corner with everything on is 22.
- **A corner carries u, v and "how near" (w), not S, T and Q.** Until now the PC scaled Q
  for each triangle (the nearest corner 2**31) and moved u and v by whole textures for each
  triangle. A corner that six triangles share cannot carry six scalings. So the FPGA scales:
  it moves the three w of a triangle left until the largest is just below 2**31, and
  multiplies u and v by that. One fixed scale for the whole scene was the other way; it
  leaves a far triangle with few bits (a unit of S is 1/128 of a texel at 4,096 times the
  nearest distance).
- **The FPGA sorts the corners**, by y and then x: the order in which the library sends a
  list's corners. So a triangle by numbers gets the very words it gets as a list of values
  at the corners, and what is drawn does not depend on the order of the numbers.
- **Triangles can be left out by the way they go round** (the far side of a solid), in the
  FPGA, since the PC cannot leave a triangle out of the middle of a strip.
- **The level's word stays the PC's** (decided in stage 3), one word a triangle, sent after
  the number that completes it.
- **Nothing else changes**: the two set-up modules and the engine take the list as before.

## How it works

Four registers: where the next corner's word goes, the word, the kind (list, strip, fan,
and what is left out), and the numbers. `gather` in the model makes the list of values at
the corners from three kept corners; the rest is stage 3.

The library has `Raster.keep()` and `Raster.draw()`, and a fourth way for
`Raster.triangle()` ("kept": three corners of its own and their three numbers), so that
everything that draws triangles can be run this way.

## Numbers

- The model's tests: 214 pass. 50 of them run four ways now, 14 run once (7 of those are new).
- A grid of 7 by 5 squares, 70 triangles, depth only: 631 words as lists of values at the
  corners, 357 as kept corners and a list of numbers, less as strips.

## What was checked

- **Every test of the model the fourth way**: pixels, depth, colours, textures,
  perspective, levels, fog. All passed at the first run but three, which counted or
  compared the words sent.
- **The same picture four ways**, write for write: 600 random triangles with colours and a
  texture without perspective.
- **The sort** against Python's, 20,000 times, with corners in one row and at one place;
  "turned over" against the sign of the area.
- **The scaling and the products** against fractions, 5,000 triangles.
- **Strips and fans** against the same triangles sent one by one.
- **Leaving out** against the area's sign, 400 triangles; whole grids as strips, lists and
  fans, mirrored and not.
- **Perspective with shared corners** against the surface's exact texel, 40 meshes up to
  3,000 times the nearest distance away.

## What went wrong

- **The first sort kept two corners of one row in the order they came in.** The picture was
  the same as the lists' but the pixels of some triangles were written in another order,
  and the test that compares write for write said so. Sorting by x as well made the two
  ways the same, and made the result independent of the numbers' order.
- **A strip goes round the other way than I had it.** Its first triangle is top left,
  bottom left, top right. The model was right; my test's expectation was not.
- **Four tests of my own were wrong before the model was**: no depth buffer cleared, a grid
  that did not cover the surface, the same words written twice so that nothing "changed".

## What is not built

- No hardware. The module (`rast_gather`) and its wiring are the next two steps.
- The demo does not share corners yet.

## Angles for a write-up

- Why a shared corner cannot carry S, T and Q, and what a floating point exponent has to do
  with it.
- A tie-break that nobody would see in the picture, found by comparing the order of writes.
