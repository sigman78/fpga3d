# Edge setup in the FPGA: design

*Note of 2026-12-30: with version 3 of the registers every triangle comes from the vertex buffer, and `RAST_PARAM`, `RAST_MODE` bit 11 and the formats `pc_setup` and `unindexed` are gone (`draw-calls.md`, step 2). The arithmetic is as described here.*

*Note of 2026-12-22: the submission formats have other names now. `positions` was dropped (it was a halfway
stage), `gradients` is `pc_setup` and obsolete, `vertices` is `unindexed`. Bit 11 of `RAST_MODE` alone turns on
all of the triangle setup, edge setup and attribute setup, and bit 12 something else (vertex alpha). The text below is as it was written.
`hist/2026-12-22-triangle-formats.md`.*

*2026-12-20. The plan for the step, written before any hardware. All five steps of work (at
the end) are done: the design on the board takes a triangle as its three vertex positions,
and the demo and the board check send them so. Measured on the board: 2,215 to 2,716
triangles a second with every feature on, 5,148 to 9,775 with depth only.*

Today the PC sends a triangle as numbers that are ready to interpolate with: for each edge
where it is in the first row and how it moves per row, for each attribute (depth, colour,
texture) its start value and its gradients. The aim is to send a triangle the classic way,
as three vertices with their attributes, and to have the FPGA work the rest out. That is
four steps, of which this document is the second:

| Step | What | State |
| --- | --- | --- |
| 1 | Settle the arithmetic on the PC: what precision is needed, with numbers of what size | done (`hist/2026-12-20-setup-without-fractions.md`, `-float-setup.md`, `-precision-rule.md`) |
| 2 | **Edge setup in the FPGA**: the PC sends the vertices' x and y, the FPGA works out the nineteen words of edge parameters | this document |
| 3 | Attribute setup in the FPGA: the PC sends each attribute as it is at the three vertices | done, on the board: `attribute-setup.md` |
| 4 | Vertices shared between triangles (strips, indexed vertices) | done, on the board: `vertex-buffer.md` |

## Decided before this step

- **The attributes are still interpolated with gradients** (user, 2026-12-20). The other
  way, working each pixel's attributes out from the three vertices with weights, as graphics
  chips do now, would make the setup shorter and put fourteen or more wide multipliers into
  the path of every pixel, where the clock is tight. Setup runs once a triangle, one
  operation after another on one multiplier and one divider, in a gap of thousands of
  clocks. (`hist/2026-12-20-precision-rule.md`, last section.) Weights become the better
  answer if pixels are ever to be drawn several at a time or in tiles.
- **The rule for precision** (user, 2026-12-20; `design.md`, "How precise"): edges exact,
  always; interpolants within 1 in the last bit of the exact ones; nothing promised for
  triangles thinner than a pixel. This step is all in the first line: edges are whole-number
  arithmetic, and the FPGA's must give the same pixels as the PC's, with no tolerance.

## What changes for the PC

A mode bit, "edge setup" (bit 11 of `RAST_MODE`; the parked alpha blend had 10 and 11 on an
older base and has to move anyway). With it, a triangle's parameter list begins with six
words in place of words 0 to 18:

    x and y of the top vertex, of the middle one, of the bottom one

each a whole number of sixteenths of a pixel, -32767 to 32767, as the library has them now
after rounding. Top to bottom means sorted by y; two with the same y may come in either
order. The PC sorts, as it does now. Everything after (depth, colours, texture, the triangle
LOD) is as it was. Without the bit, the list is the one of today, and both stay: the same
triangle sent in both formats must give the same picture, which is the main test of this
step.

The six words take the list's places 0 to 5, and after word 5 comes word 19. When the list is
complete the FPGA makes words 0 to 18 from words 0 to 5, in the same places, and draws as
ever. (Settled in step 1, with the model. It makes the list's count the only thing that the
mode bit changes while words come in, and says what happens if the bit changes within a
list without anything more to keep.)

What it saves, at 5 bytes for a list and 2 for a word:

| Triangle | Words now | Bytes now | Words then | Bytes then | |
| --- | --- | --- | --- | --- | --- |
| depth only | 25 | 55 | 12 | 29 | -47% |
| depth and colours | 43 | 91 | 30 | 65 | -29% |
| depth and texture | 37 | 79 | 24 | 53 | -33% |
| everything (colours, texture in perspective, mip levels) | 62 | 129 | 49 | 103 | -20% |

At 3 Mbaud, 300,000 bytes a second: 2,326 triangles a second with everything now, 2,913 then.

Two things stay the PC's, because the words for the interpolants need them until step 3:
the first pixel of the first row (the long edge's x there) and the long edge's whole step per
row. Both are whole-number arithmetic that the library has already (`Edge.at_row`,
`dx // dy`); they have to be the FPGA's numbers exactly, and the test above says whether they
are. The PC also goes on dropping triangles that have no pixels; the FPGA has to cope with
one all the same (see below).

## What the FPGA works out

All in whole numbers. With a, b, c the vertices from top to bottom, and `height` the surface's:

    first row of a y:   (y + 7) >> 4                      the first row whose centre is at or below y
    top    = max(first row of a.y, 0)
    bottom = min(first row of c.y, height)
    middle = first row of b.y, held between top and bottom
    rows along the first short edge  = middle - top
    rows along the second            = bottom - middle
    direction = sign of (b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y)
    rejected if top >= bottom, or if that product is 0,
             or if the vertices are not in order (a.y <= b.y <= c.y)

A rejected list ends without a triangle, and none is counted. The check of the order
is two comparisons, and with it the divider never gets an edge that goes upwards: an edge is
worked out only if it has rows, and then its dy is above 0.

and for each of three edges (a to c from `top`; a to b from `top` if it has rows; b to c from
`middle` if it has rows), with (xa, ya) its upper end, dx and dy its extent, `row` its first:

    p      = (xa - 8) * dy + dx * (16 * row + 8 - ya) + 16 * dy - 1
    x, e   = quotient and remainder of (p >> 4) by dy
    step, n = quotient and remainder of dx by dy
    d      = dy

These are the five words that `rast_edge` steps with, and it stays as it is.

Two things differ from what the library sends today, and both make the hardware smaller:

- **No greatest common divisor.** The library divides e, n and d by what they have in
  common, to be sure of 16 bits. Counting the remainder in 1/dy of a pixel does that too: dy
  is at most 65,534. (The remainder's lower four bits, the part below 1/dy, are dropped.
  They can never matter: every row adds a whole number of 1/dy.) The words are other numbers
  than the library's, for the same edge.
- **Plain division of numbers that are not negative.** p and dx can be negative, and what is
  wanted is the quotient rounded down. Adding dy * 65536 to the dividend first makes it
  positive and changes the quotient by 65536, which the 16 bits that are kept do not see.

Checked in Python before writing this down (not in the repository): 144,265 edges of every
kind, among them the longest and the steepest there are, stepped through 28 million rows
with these words and with the library's: the same x in every row. The sizes that came out: p
32 bits, the two products in it 32 bits each, the dividends 33 bits, the quotients 17.

## Hardware

- **`rtl/common/div_serial.sv`**, new: quotient and remainder of two numbers that are not
  negative, one bit of the quotient a clock, by subtracting and shifting. Widths are
  parameters: 33 by 16 bits with 17 bits of quotient here, 64 by 32 in step 3. Proof: for
  small widths, every dividend and divisor (quotient * divisor + remainder is the dividend,
  and the remainder is below the divisor); test: random numbers at the widths used.
- **`rtl/rast/rast_edge_setup.sv`**, new: when a list is complete it takes the six position
  words from the list's places 0 to 5 and goes through the sums above in order, with one
  multiplier (17 by 17 bits with signs, one of the chip's 156 blocks, of which the design
  has 12 in use) and the divider. It writes the nineteen words into the parameter list where
  the engine reads them, one a clock, through the same way in as the bus has: nothing is
  added between the list and the engine.
- **`rast_regs`**: with the edge setup bit, the count goes from word 5 on to word 19; the
  last word starts the setup, and the setup starts the drawing, or ends the list without
  drawing if the triangle is rejected. "Busy" covers the setup, so the next write waits as
  it does for a drawing.
- **`rast_edge`**, `rast_engine`: unchanged.

Time: six divisions of 17 clocks and eight multiplications, with the bookkeeping about 150
clocks a triangle, under 2 microseconds; the 26 bytes saved are 7,200 clocks on the line.
Size, estimated: about 300 flip-flops (96 of them the vertex positions), one multiplier block.
(As built, step 3: 148 clocks; 436 flip-flops, 631 lookup tables, one multiplier block.)

A promise becomes a proof. `rast_edge` asks its user for n < d and e < d at every step, and
says "it is the PC's to keep". With the setup in the FPGA both are remainders of a division
by d, and the divider's proof says a remainder is below the divisor.

## Checks planned

1. The model (`sim/models/raster_model.py`) gets the `positions` list and says what the FPGA
   works out, in the formulas above. Its tests: every triangle test there is, run in both
   formats, must give the same pixels; the sheets of triangles in which every pixel is
   written exactly once, in the `positions` format.
2. `div_serial`: proof and test as above.
3. `rast_edge_setup` against the model: random vertex positions, the extremes of the range,
   triangles without rows and without area, word for word.
4. The rasteriser's and the whole system's tests in the `positions` format; deliberate
   faults in each new module, counted.
5. Eight placements (`make seeds`), at least 7 of 8 at 83.33 MHz as before; the new logic is
   off the pixels' path, but any change deals the placement again.
6. On the board: the triangle check in both formats, the demo in both, and triangles a
   second measured in both.

## The order of work

1. Model and library: the `positions` list in Python, tests in both formats. No hardware.
   **Done** (`hist/2026-12-20-corners-in-the-model.md`): `edge_setup_words` in the model is
   the definition of what the FPGA works out; a model made with `corners=True` has the list,
   the library sends it after `Raster.edge_setup(True)`.
2. `div_serial` with its proof. **Done** (`hist/2026-12-20-serial-divider.md`): 55 flip-flops
   at the edge's size, a division in 17 clocks; not used by anything yet.
3. `rast_edge_setup` with its test against the model. **Done** (`hist/2026-12-20-setup-module.md`):
   148 clocks for a triangle (109 if one of the short edges has no rows), 436 flip-flops, 631
   lookup tables, one multiplier block, synthesised alone; no proof of its own. Not wired
   into the rasteriser yet.
4. Wiring: `rast_regs`, the mode bit, the system's tests. **Done**
   (`hist/2026-12-20-corners-wired-in.md`): mode bit 11 in the hardware; the rasteriser's
   whole test runs a second time with every triangle sent in the `positions` format. Not
   placed and routed, not on the board.
5. Timing, bitstream, board, measurements; the library sends the `positions` format by
   default. **Done** (`hist/2026-12-20-corners-on-the-board.md`): 8 of 8 placements at 83.33
   MHz after one cut; the board check passes in both formats; the demo and the check send
   the `positions` format to a design that has edge setup (`has_edge_setup`), `--gradients`
   (then called `--edges`) for the other format. The `Raster` class itself still starts with
   the `gradients` format;
   `Raster.edge_setup()` turns edge setup on.

Each is a step of its own with a walk through the code, as before.

## Open, for the user

- **A mode bit, or the only format?** Planned: a mode bit, both lists kept, at least until
  step 3 is in. Dropping the old list later would take the nineteen words' places out of the
  registers' count, nothing more.
- **When the setup runs.** Planned: when the list is complete. It could start as soon as
  the six position words are in and be done long before the rest of the list has arrived (a
  word takes 555 clocks on the line), which would cost no time at all, and more cases to
  check. Under 2 microseconds a triangle did not seem worth that.
- **Who sorts the vertices.** Planned: the PC, until step 4, where vertices come in an order
  that the triangles share and the FPGA has to sort (three comparisons).
- **The C++ player** ([vgafpga-demo](https://github.com/sigman78/vgafpga-demo)) makes its own lists and would need the same change to
  use the `positions` format; nothing forces it to, since the old list stays.

## Step 3, sketched

For each interpolant the PC would send the attribute at the three vertices (three words of 32
bits in place of three: start, per row, per pixel, so the list gets no shorter there; what
goes is the PC's arithmetic and, in step 4, the vertices sent twice). The FPGA would work out
start and gradients with the same divider at 64 by 32 bits, about 21 divisions a triangle,
roughly 1,400 clocks. From the study: with a true division for each word, depth and colour
words come out as the exact ones. A reciprocal of the area to 32 bits and multiplications,
which would be faster, was up to 3 off in a depth word, outside the rule; to 40 bits it was
exact. So: divisions, time being no concern. Still to settle then: whether S, T and Q are
made from u, v and w on the PC or in the FPGA, the triangle LOD (a logarithm), and what to
do with a triangle whose gradients do not fit 32 bits.
