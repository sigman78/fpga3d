# A scissor rectangle, and textures that stop at their edges

*2026-12-21, on `main`. The first two items of the specification's missing list
(`gpu-spec.md`), built in one step because they touch the same files: a scissor rectangle
for triangles, and clamp addressing for each of a texture's two coordinates. About 250 LUTs
and 140 flip-flops; no clock more for a pixel or for a triangle.*

## How it came about

The specification written the same day listed what a unit of this class is expected to have
and this one did not. Asked what was next, the answer put these two first: both small, and
without them sprites, signs, skies and anything drawn into a part of the screen come out
wrong. The user: "push main, then fix the UART FIFO site, clamp and scissor". No design had
been agreed for either, so the conventional choices were taken and are written down here to
be looked over.

## The scissor rectangle

Two registers, in the style of `RAST_DST_SIZE`:

| Register | Bits 10:0 | Bits 26:16 |
| --- | --- | --- |
| `RAST_SCISSOR_MIN` (+0x60) | left column | top row |
| `RAST_SCISSOR_MAX` (+0x64) | first column right of it | first row below it |

A pixel is drawn if it is inside the rectangle and on the target. The choices:

- **No enable bit.** After reset the rectangle is 0, 0 to 1024, 1024, larger than any
  target, and that is "off". One state less to keep in step, and the library's `scissor()`
  without arguments writes those values.
- **The far side is exclusive**, as the target's size is: `scissor(0, 0, 160, 240)` and
  `scissor(160, 0, 320, 240)` are the two halves of a screen, with no column drawn twice.
- **A rectangle the wrong way round is empty**, and draws nothing. Not an error.
- **Triangles only.** The depth buffer's clear writes all of it, and the 2D unit's fill and
  copy have their own rectangles. (OpenGL holds its clears to the scissor; Direct3D of that
  time does not. A clear of a part is a depth-only quad here, should it be wanted.)
- **Nothing in triangle setup changes.** A triangle wholly outside the rectangle is still
  set up and counted in `RAST_TRIANGLES`; its rows are stepped over.

In the hardware it is the engine's walk and nothing else, because the walk already steps
over what is off the target: a row that is not drawn costs four clocks, and in a row the
pixels between the long edge and the first drawn pixel cost one each. `rast_regs` works the
rectangle out as far as it is on the target (`clip_x0`, `clip_y0`, and `clip_x1`, `clip_y1`
as the smaller of the rectangle's far side and the target's), a clock after any write, and
the walk uses those four where it had 0 and the target's width and height:

- a row is drawn if `clip_y0 <= y < clip_y1`;
- walking left from the long edge, the row stops at the short edge or at `clip_x0`, and the
  flag `beyond` (the pixel is right of what is drawn) compares with `clip_x1`;
- walking right, it stops at the short edge or at `clip_x1`, and a new flag `early` (the
  pixel is left of `clip_x0`) takes the place of the sign bit of x.

The engine no longer has the target's height at all.

Pixels outside are not counted in `RAST_PIXELS`, as those off the target never were.

## Clamp addressing

`RAST_TEX_SIZE` bit 11 clamps u and bit 12 clamps v; without them a coordinate wraps and the
texture repeats, as it always did. A bit each, because a texture can want both: a wall's
trim repeats along the wall and stops across it.

What it takes was written into `plan.md` on 2026-12-19: after the per-pixel division the
hardware kept 8 whole bits of u and v, enough to wrap and not enough to know that a
coordinate is outside a texture 256 texels wide, or on which side. So:

- `rast_persp` now gives u and v as signed numbers of 20 bits: 4 of fraction, 8 of texel,
  7 above those and the sign. They were there in the multiplier's product; nothing is
  computed that was not before. The shift by the mip level is an arithmetic one now.
- The engine's stage 20 takes the half texel off (for bilinear filtering) on the wide
  number, and stage 21 looks at it: a clamped coordinate whose whole part is negative
  becomes texel 0, one at the level's last texel or beyond becomes that last texel, and in
  both cases the fraction becomes 0.
- Nothing after that knows. The neighbour that filtering reads is still "the next texel,
  wrapped", so at the last texel it is texel 0 of the opposite edge: it is read, and with a
  fraction of 0 it weighs nothing. The plan's note had the neighbour stopped at the edge
  instead; this way the 105 bits that a pixel takes through the queue stay as they are, and
  stage 24, on the cache's path, is not touched.

The level's own size is used, so the edge is right in every mip level.

The price of that shortcut: a filtered pixel at a clamped edge still asks the cache for the
block that holds the opposite edge's texel. For textures of 8 by 8 or less it is the same
block. For larger ones a row of pixels along an edge can fetch a block it gets nothing
from. That is traffic, not a wrong pixel; it is in the model the same way, so the model's
count of fetches and the hardware's agree. If it shows in a measurement, the neighbour can
be stopped at the edge with two bits more through the queue.

The range: the 20 bits tell coordinates apart up to 4,096 texels either way. The library
asks for half of that, 2,048, which is what perspective allowed already. One thing in the
library had to give: for perspective it moves a triangle's u and v by whole textures
towards 0, which is free for a repeating texture and wrong for a clamped one. It now moves
only the coordinate that repeats (`Raster._wrap`).

## The library

- `Raster.scissor(x0, y0, x1, y1)`, and `scissor()` for none. A new `Raster` writes "none",
  so a program does not inherit the last one's rectangle.
- `Raster.texture(..., clamp=True)`, or `clamp=(u, v)`.
- `has_scissor(link)` and `has_clamp(link)` say whether the design on the board has them,
  by writing a bit and reading it back, as the other probes do.
- `raster.py check` draws with random rectangles and random clamping when the board has
  them.

## How it was checked

- The model first (`sim/models/raster_model.py`), with tests that say what must come out
  with no reference to the model's own arithmetic: a texture drawn one pixel a texel around
  its edges gives the nearest edge's texel in each clamped direction and repeats in the
  other; filtered and enlarged four times, the two pixels nearest a clamped edge are that
  edge's texel alone, where a repeating texture gives a mix, and all other pixels are the
  same in both; level 1 clamps at its own four texels; coordinates 1,000 and 2,040 texels out
  give the edge. For the scissor: forty rectangles over one random scene, each compared
  pixel by pixel, colour and depth, with the scene drawn without one.
- Each test was seen to fail with the model broken on purpose: the fraction not set to 0;
  the left side or the bottom of the rectangle ignored.
- The hardware against the model, write for write and read for read: two new tests,
  `scissored` and `clamped_textures`, with the memory stalling or not, and any words in the
  two scissor registers in `any_parameters`. Both fail with the hardware broken on purpose
  (the left stop ignoring the rectangle; the fraction not set to 0).
- `make check`: 290 tests, lint, the video simulation, the 15 proof files.
- 16 placements: 15 meet 83.33 MHz, 79.91 to 95.61, middle 91.50 (before: 16, middle 91.56).
  The one that fails is the blender's waiting FIFO to its multiplier, a small block RAM
  that landed far from its reader; none of the new logic is among the slow registers of any
  placement.
- On the board (seed 7, 94.21 MHz, loaded into SRAM): `raster.py check`, 20 rounds, seed 913,
  in each of the four submission formats: all ok. The probes say the board has both.

## In the demo

The user, the same evening: "wire clamp in scissor tests in animated demo we already have
and build it". `raster.py demo` now has a window in the upper left (`draw_window`;
`--no-window` leaves it out), 104 by 80 pixels, sliding a little to and fro:

- **The scissor rectangle** is the window. A dark ground is drawn 12 pixels larger than it on
  every side, and a square sign of 92 pixels turns in it, so its top and bottom are always
  outside and its corners come out at the sides. What is seen ends at the outline. The
  ground is drawn with the depth compare function "always" at the farthest depth: the
  window's own depth clear, of its pixels and no others. The outline and two marks are the
  2D unit's, which the rectangle does not hold.
- **Clamping** is the sign. It shows the crate's texture with coordinates that reach 0.3 of
  the texture past each edge, four ways in turn, 2.5 seconds each: u and v clamped (one
  crate, its edge texels drawn out to the rim), only u, only v, neither (crates tiled). The
  left mark is lit while u is clamped, the right one while v is.

It is four triangles and about 380 bytes a frame more: 3,385 bytes a frame with it, still a
frame every sixtieth (59.5 a second over 600 frames), the FPGA busy 2.96 ms a frame where it
was 2.65. Frames read back from the board's memory show what is described here. A test
(`test_the_demo_window`) holds it on the model: every pixel inside the outline is written,
none outside, no scissor rectangle is left behind, and the marks say what `RAST_TEX_SIZE`
has.

## Left open

- Whether the depth clear should be held to the scissor rectangle. It is not.
- Whether the filtered neighbour at a clamped edge should be stopped at the edge, to save
  the fetch. Not measured.
- The crate's frame is one plain wood all round, so clamped it reads as a crate with a wide
  frame. A texture with a different colour at each edge would show the drawn-out texels
  more plainly.
