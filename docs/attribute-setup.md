# Attribute setup in the FPGA: design

*Note of 2026-12-30: with version 3 of the registers every triangle comes from the vertex buffer, and `RAST_PARAM`, `RAST_MODE` bit 11 and the formats `pc_setup` and `unindexed` are gone (`draw-calls.md`, step 2). The arithmetic is as described here; `sim/models/setup_study.py` was deleted the same day, since it runs only with the library of commit `7cab9b1`, where it can still be found.*

*Note of 2026-12-22: the submission formats have other names now. `positions` was dropped (it was a halfway
stage), `gradients` is `pc_setup` and obsolete, `vertices` is `unindexed`. Bit 11 of `RAST_MODE` alone turns on
all of the triangle setup, edge setup and attribute setup, and bit 12 is free. The text below is as it was written.
`hist/2026-12-22-triangle-formats.md`.*

*2026-12-20. A plan, written before any model or hardware. Third of the four steps towards
sending triangles as vertices (`plan.md`). Four things in it were the user's to decide; each
had a recommendation, and the user took all four the same day ("go with all four
recommendations").*

*Built so far: steps 1 to 3 of 4 (the same day; see "The order of work"): the list in the
model and the library, the module `rast_attr_setup`, and its wiring into the register block
behind mode bit 12. All of it in simulation, and placed and routed (7 of 8 seeds at 83.33
MHz). On the board it went together with stage 4 (`vertex-buffer.md`), in one bitstream:
the board's check passes with triangles sent in this format, and a grid of small triangles
with everything on is 3,858 triangles a second, 73.1 bytes each
(`hist/2026-12-20-corners-kept-on-the-board.md`).*

Stage 2 (`edge-setup.md`) took the edge parameters off the line: a triangle's list begins
with its three vertices' x and y. What still goes over the line ready-made is every
interpolant: depth, red, green, blue, and the two or three texture coordinates, each as six
words (its start value, its gradient per row, its gradient per pixel). In this stage the PC
sends each attribute as it is at the three vertices, and the FPGA works the six words out.

## What it is for

Two things, and the second is the larger.

**Fewer bytes, some.** A list of 5 bytes and 2 a word:

    list                                         now (`positions`)    with this stage
    depth only                                   12 words, 29 bytes    9 words, 23 bytes
    shaded                                       30 words, 65 bytes   15 words, 35 bytes
    shaded, textured, perspective, mip levels    49 words, 103 bytes  34 words, 73 bytes

Depth goes from six words to three, colour from eighteen to six. The texture coordinates do
not get shorter: they are 32 bits each at a vertex as they are 32 bits in a start word now
(three vertices, two words: the same six words an attribute). On the line at 3 Mbaud the
last row is 2,913 triangles a second now and would be 4,110.

**A vertex becomes a thing of its own.** After this stage a triangle is three times "x, y,
depth, colour, texture" and one word for the triangle LOD: 11 words a vertex with everything on.
That is what stage 4 needs: a triangle that shares two vertices with the one before sends
one vertex, 11 or 12 words, 29 bytes, about 10,000 triangles a second on the line. With
ready-made gradients nothing can be shared, since every triangle has its own.

## Decided before this step

- **The attributes are still interpolated with gradients** (user, 2026-12-20): the engine is
  not touched. This stage makes the same six words an attribute that the PC makes now, and
  hands them to the same engine.
- **The rule for precision** (user, 2026-12-20): an interpolant's words within 1 in the
  last bit of the exact ones; nothing promised for triangles thinner than a pixel.
- **Plain divisions, not one reciprocal** (`sim/models/setup_study.py`, measured): dividing
  each word by the area gives the exact words for depth and colour; a reciprocal of the area
  to 32 bits gives depth words up to 3 off, outside the rule.

## What changes for the PC

A mode bit, "attribute setup" (bit 12 of `RAST_MODE`), which goes with bit 11. With it
the list is:

    0..5      x and y of the three vertices, top to bottom           (as in stage 2)
    then      depth at the top, the middle, the bottom vertex        3 words, 0 to 65535
    shading   red and green in one word, blue in the next, a vertex  6 words, 8 bits a colour
    texture   u and v at each vertex, 32 bits each, 16.16            12 words
     or, in perspective: S, T and Q at each vertex, 32 bits each     18 words
    levels    the triangle LOD                                       1 word, the PC's as now

**As built in the model** (step 1): an attribute's per-vertex values go into the list's
places where its six words will be, and those take their place afterwards. No new places:
the list stays 62 long.

    19..21   depth at the top, the middle, the bottom vertex
    25..30   a vertex's two colour words, top, middle, bottom: red in the upper half and
             green in the lower; blue in the lower half of the next
    43..48   S (or u) at the three vertices, low half first, signed
    49..54   T (or v), the same
    55..60   Q, the same, not signed (it is 2**31 at the nearest vertex)
    61       the triangle LOD

After word 21 comes 25, 43 or the end; after 30 comes 43 or the end. Bit 12 without bit 11
changes nothing. This is attribute by attribute, not vertex by vertex; the order on the line
is the count's business and can become vertex by vertex in stage 4 without moving a place.

The PC still sorts the vertices by y, still divides u and v by the distance for S, T and Q,
and still works the triangle LOD out (one logarithm a triangle, cheap on a PC and awkward
in an FPGA). It no longer works out areas, slopes or start values: its triangle setup
shrinks to rounding and packing.

## The arithmetic

It is the study's "fixed" way: per-vertex values as whole numbers of 1/65536, everything
after that whole numbers of a known size. With a, b, c the vertices (sixteenths of a pixel)
and va, vb, vc an attribute's values at them:

    area   = (b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y)      (edge setup has it)
    across = (vb - va) * (c.y - a.y) - (vc - va) * (b.y - a.y)
    down   = (vc - va) * (b.x - a.x) - (vb - va) * (c.x - a.x)
           (all three with their signs changed if area is below 0)

    per pixel = round(16 * across / area)
    per row   = round(16 * down / area) + step * per pixel             (step: the long edge's)
    start     = round(va + (across * dx + down * dy) / area + bias)
                dx, dy: from vertex a to the centre of the first pixel (the long edge's x in
                the first row; edge setup has both), bias half a unit for depth and colour

Each "round" is one division by the area. So an attribute costs six multiplications and
three divisions; a triangle with everything on has seven attributes.

**As built in the model** (`attr_setup_words` in `sim/models/raster_model.py`, which is the
definition from here on): the start is `va + round((across * dx + down * dy) / area)`, plus
32768 for depth and colour. It is the same number (va is whole), and the division is
shorter by the 32 bits of va. And `step` is the long edge's whole step with all its 17
bits: the list's word 5 has 16, which is one short for an edge a sixteenth of a pixel high
(a test found the difference; such a triangle has one row and never adds "per row", but
its words would not be the exact ones).

**Sizes**, measured on 20,000 triangles around a screen and 20,000 over the whole range:

    area                     25 bits around a screen, 32 over the whole range
    a gradient's dividend    50 and 53 bits
    a start's dividend       58 and 65 bits
    a quotient               up to 39 and 47 bits, with its sign

**The quotients do not fit 32 bits, and that must stay right.** Of the test's attributes
around a screen, 2.5% have a word whose quotient is outside 32 bits (14% over the whole
range). These are attributes with steep gradients on narrow triangles. Today's words wrap
around for them, and the picture is right all the same where it can be: "per row" is the sum
of two large numbers that wrap and nearly cancel. So the FPGA must give the low 32 bits of
the true quotient, not a clamped number and not a rejected triangle. That fixes the
divider's size: it works the whole quotient out, up to 66 bits, and the low 32 are kept. The
divider of stage 2 does that at any size (`div_serial`, proved at 64 by 32 bits; here about
67 by 34).

**Sizes with the start as built**, on 140,000 attributes of each set, without the sign:

                             around a screen   whole range   any words at all (worked out)
    area                           25              32              32
    across, down                   45              48              49
    a gradient's dividend          50              53              54
    a gradient's quotient          39              47
    the start's dividend           55              64              68
    the start's quotient           35              46

So the divider is 68 by 32 bits if it is to be right for any words, 64 by 32 for what the
library sends.

## How precise: the rule read for per-vertex values *(decided)*

The rule says "within 1 in the last bit of the exact ones". Exact for what input? Today the
PC rounds once, at the end. After this stage it rounds an attribute at each vertex to what
the list carries, and the FPGA is exact from there.

- Depth and colour are whole numbers at the vertices already: nothing changes. The study's
  fixed way gave the exact words for both, with no word off, on 4,000 triangles of each set.
- The texture's S, T, Q (or u, v) are rounded to 1/65536 at each vertex. Against the plane
  through the values *before* that rounding, start and gradient words were up to 15 off in
  the study. Against the plane through the values *as sent* they are exact.

**Decided (user, 2026-12-20; it was the recommendation): "exact" means exact for the
per-vertex values as the list carries them.**
The vertex's rounding is the same grain as today's start word (1/65536 of what is
interpolated), so a texture sits as exactly at a vertex as it does at a triangle's first
pixel now. The alternative, more bits a vertex for the texture, costs words on the line.

## The hardware

- **`rast_attr_setup`** (new): one attribute after another, each as the sums above, on one
  multiplier (a few of the chip's blocks: the products are up to 53 by 17 bits) and one
  wide `div_serial`. It writes six words an attribute into the list's places 19 and on, the
  way `rast_edge_setup` writes words 0 to 18.
- **`rast_edge_setup`**: gives what it already has to the new module: the area with its sign,
  and the long edge's x and step in the first row.
- **`rast_regs`**: bit 12; with it the list has the per-vertex values in places of their
  own, and the last word starts edge setup and then attribute setup.
- **`rast_engine`**, the interpolators, the pixels' path: unchanged.

**As built** (step 2, `rtl/rast/rast_attr_setup.sv`):

- One attribute after another, in the order depth, blue, green, red, S, T, Q. An attribute's
  per-vertex words are all read before its six are written, and red is the last colour,
  because its six words go where the three colours' per-vertex words were.
- The multiplier is 50 by 18 bits: three of the chip's blocks side by side (17, 17 and 16
  bits of the long number), each into a register, their sum into one more. Seven products
  an attribute: four for across and down, one for the step times "per pixel", two for the
  start.
- The divider is `div_serial` with a quotient of 68 bits and a divisor of 32 (a dividend
  register of 100). Half the area is added to a dividend for the rounding, and area * 2**67
  to make it positive: that changes the quotient by 2**67, which the low 32 bits do not
  see. For that the dividend must be below 2**67 either way. Worked out for any words: the
  largest, the start's, is below 2**65.6. (The table above has 68 bits for it; that was a
  bound, not the largest.)
- `rast_edge_setup` gives the triangle: the vertex positions as it kept them, the area
  without its sign (32 bits), the direction, the top row, the long edge's x there and its
  step with all 17 bits. Sixty-five flip-flops more there (not in the design yet: nothing
  reads them).
- Measured: 250 clocks for an attribute of one word a vertex, 255 for one of two; 250 for
  depth only, 1,762 for all seven (estimated: 1,600). 804 flip-flops, 1,180 LUTs and 278 carry
  cells, 3 multiplier blocks, synthesised alone (estimated: 600 to 900, three to five).
  Placed alone, one placement: 109 MHz. That is a first look, not the design's timing.

**Time**, estimated: a division of about 67 clocks, three an attribute, and the
multiplications: about 230 clocks an attribute, 1,600 for seven, on top of edge setup's 150.
That is 21 microseconds a triangle. The new list takes 20,300 clocks to come in over the
line (73 bytes), so the setup is done long before the next triangle is there. In the demo
(11.8 triangles a frame) the FPGA would be busy about 0.25 ms more a frame, of 16.7.

**Size**, estimated: 600 to 900 flip-flops, three to five multiplier blocks. Stage 2's
estimate was low by a third (300 flip-flops said, 436 built), so the upper number is the
one to plan with.

## How it will be checked

- **The model defines it** (`attr_setup_words` beside `edge_setup_words`): the arithmetic above in
  whole numbers. Tested against the exact reference (`Whole` in the study) on the per-vertex
  values as sent: the same words. The library sends the new list; every model test runs
  in the third format too.
- **The divider** proved at its new size (the proof does not depend on the size).
- **`rast_attr_setup`** against the model, word for word, as `rast_edge_setup` was; deliberate
  faults, counted.
- **The rasteriser's and the system's tests** a third time with attribute setup.
- **Timing** over eight placements; `busy` from a flip-flop from the start this time.
- **On the board**: the check in all three formats, the demo, triangles a second.

## The order of work

1. **Done** (2026-12-20). Model and library: the new list in Python, `attr_setup_words`, tests
   in three formats. No hardware.
   - `RasterModel(..., values=True)` has mode bit 12 (the hardware's model does not keep
     it yet); `raster.triangle_words(..., attr_setup=True)` and `Raster.attr_setup()` send
     the list.
   - `attr_setup_words` gives the exact words (class `Whole`) for the per-vertex values as
     sent: 43,335 attributes of 10,445 triangles, 2,252 of them with a gradient outside 32
     bits, and more than 3,000 triangles with any words at the vertices, three kinds of
     attribute each. No word off.
   - Every test of the model runs a third time with this list: 157 tests, all pass, the
     ones in perspective and with mip levels too.
   - 22 of 22 deliberate faults in the model and the library are stopped.
   - The demo on the model, four frames: 0 pixels and 0 depths differ from today's list.
     Two scenes of 60 random triangles in perspective: 2 and 3 pixels of 76,800 differ, by
     one step of a colour part. The texture's words are up to 6 from the library's own
     (which round once, at the end) around a screen; 14 of 35,748 are more than 1 off.
   - Words sent for the demo's first frame (11 triangles): 646 in the `gradients` format,
     503 in `positions`, 362 in `vertices`.
2. **Done** (2026-12-20). `rast_attr_setup`, in simulation only. Not wired in: the design on
   the board is as it was.
   - `sim/cocotb/test_rast_attr_setup.py` on `tb_attr_setup.sv` (edge setup, then attribute
     setup, on one list of 62 words, written the way the register block writes): 8,760
     triangles with 32,925 attributes, every word of the list as the model's; 1,302 of the
     attributes with a gradient per pixel outside 32 bits. 11,240 rejected lists: no word
     written. Sixteen examples by hand; a reset at every clock of a short setup.
   - 56 of 56 deliberate faults stopped (49 in the module, 7 in what `rast_edge_setup` gives;
     two more changes that are no faults passed, as they should).
   - The divider proved at 68 by 32 bits (`formal/div_serial.sby`, task `values`).
   - No proof of `rast_attr_setup` itself, as for `rast_edge_setup`: the arithmetic is the
     model's, and a solver does not multiply 50 by 18 bits.
3. **Done** (2026-12-20). Wired into `rast_regs`: mode bit 12, the shorter list's count,
   edge setup, then attribute setup, then the drawing.
   - Every test of the rasteriser a third time with every triangle sent in this format (30
     of 30), among them "any parameters" with any words at the vertices; a test of its own
     for the list (`lists_of_vertices`: every set of attributes, a rejected triangle, the
     bit turned off within a list, bit 12 without bit 11, the three formats of list after
     each other, how long a write waits, a reset in the middle of either setup). The
     system test draws its shaded and textured triangles in this format.
   - A write behind a triangle of six pixels waits 427 clocks (175 for a list in the
     `positions` format), 1,173 with colours. Two triangles of 2,944 pixels: 4,131 clocks,
     of which 2,944 are pixels (3,627 in the `positions` format, 3,405 in `gradients`).
   - 29 deliberate faults in the wiring, all stopped. One needed a new triangle first:
     the area's top bit cut off passed until a triangle with an area of 2**31 or more was
     among the test's.
   - The library asks the design which lists it takes (`format_of`), and the demo and the
     check send the shortest (`--format` picks another).
4. Timing: **done** (2026-12-20). 7 of 8 seeds meet 83.33 MHz (82.4 to 94.2; the build's
   seed 84.0); before, 8 of 8 (88.6 to 96.8). The design is 940 flip-flops, 2,070 LUTs and
   3 multiplier blocks larger. The seed that misses does so on a path of the engine that
   was there before (`c_34`), which a fuller chip routes worse. Bitstream, board and
   measurements: **done** with stage 4, in one loading of the board
   (`hist/2026-12-20-corners-kept-on-the-board.md`).

Each is a step of its own with a walk through the code, as before.

## Decided by the user

All four as recommended (2026-12-20, "go with all four recommendations"). What each was:

1. **The rule's reading** (above). Recommended: exact for the per-vertex values as sent.
2. **Colour at a vertex: 8 bits a colour, two words a vertex.** That is what the library
   takes today (0 to 255). The alternative, 16 bits a colour and three words a vertex, is
   simpler to unpack and costs three words a triangle more. Recommended: 8 bits, packed.
3. **All attributes in one go, or depth and colour first.** Depth and colour are the simple
   ones (whole numbers, exact today) and give most of the bytes saved; the texture
   coordinates need the same hardware at full width and save no bytes by themselves, but
   stage 4 needs them per vertex too. Recommended: all in one go, since the module is the
   same and only the widths differ.
4. **The triangle LOD stays the PC's.** Recommended: yes, for this stage; with shared
   vertices in stage 4 it is still one word a triangle.

## What this does not do

- No shared vertices yet: three whole vertices a triangle. Stage 4.
- Q is still scaled for each triangle on the PC (the nearest vertex's is 2**31), and u and v
  are moved by whole textures for each triangle. A vertex that two triangles share cannot
  carry both triangles' values, so stage 4 has to move that scaling into the FPGA; S and T
  would then be made there too, as u and v times Q (noted 2026-12-20, on the user's
  question whether the FPGA could do the vertices' arithmetic). Not designed.
- The PC still sorts vertices and still divides by the distance for perspective.
- Nothing for triangles thinner than a pixel beyond what holds now: their words wrap as
  today's do.

## The bounded division *(2026-12-21: designed, then built)*

*Asked for by the user ("go with the bounded divider, design first, then build"), after a
study of what the divisions cost and what a reciprocal would change
(`hist/2026-12-21-reciprocal-study.md`). No word that attribute setup makes changes; only the
number of clocks does.*

**What is slow.** A division is 70 clocks because the divider makes 68 quotient bits, one a
clock, of which 32 are kept. The 68 come from two things: the start value's sum can be as
large as 2**65.6, and a sum below 0 is made positive by adding area * 2**67.

**What is true of nearly every division.** Measured on 100,000 triangles (around the screen
and extreme ones), for every value whose gradient fits its 32 bits: a gradient's quotient is
below 2**30 either way, a start value's below 2**32. The upper bits of those 68 are then known
before the division starts, and working through them moves the dividend along without ever
taking the divisor off.

**The divider** (`div_serial`) gets a second way to start, `skip`, and a parameter `SKIP`:
with `skip` the caller promises that the dividend's upper `SKIP + DW` bits are below the
divisor. Then the first `SKIP` clocks of the long division would only move the pair of
registers `SKIP` bits to the left, and the divider starts with the pair already moved:
`QW - SKIP` clocks, and the same quotient and remainder as the long way gives for the same
dividend. With `SKIP` 0 (edge setup) nothing changes.

**Attribute setup** adds area * 2**33 to every sum that is divided (the bits are free: half
the area, which is added for rounding already, is below bit 31). Then:

- If the sum is not below 0 and below area * 2**34, the quotient fits 34 bits and is the true
  one plus 2**33. The division starts with `skip`, `SKIP` 34: 34 quotient bits, 36 clocks from
  S_DIV to the result.
- Else the division is the long one, as before, with area * 2**67 added as before: 70 clocks.
  The quotient is the true one plus 2**33 plus 2**67.

Either way the low 32 bits are those of the true quotient, which is what was kept before. So
a triangle thinner than a pixel, whose words wrap around, still gets the words it got; it only
takes as long as it did.

The test "does it fit" is one comparison of 34 bits, in the clock in which the division
starts.

**The bounds** (all as before, with area * 2**33 more in the sum): the sum was below 2**65.6
either way, and area * 2**33 is below 2**65, so the sum stays below 2**67 either way and the
long division's promise holds as it did.

**Clocks, expected:** an attribute of one word a vertex 147 (249 less three times 34), of two
153; all seven 1,048, against 1,762. Setup of an indexed triangle with everything on about
1,300, against 2,014.

**As built:** those clocks exactly (148 with depth only, 1,048 with all seven, in the test);
7 of 8 seeds at 83.33 MHz; on the board the check passes in the four formats, the FPGA is busy
about 1,390 clocks for a small indexed triangle with everything on where it was 2,100, and
strips are 15 % faster. `hist/2026-12-21-bounded-division.md` has the numbers.

**How it is checked:**

- The divider's proof (`formal/div_serial.sby`) with `SKIP`: the result is the same
  statement, "the dividend is the quotient times the divisor plus a remainder below the
  divisor", and the clocks are `QW - SKIP` after a start with `skip`.
- The divider's test: every division once more with `skip` where its numbers allow it.
- Attribute setup's test compares every word with the model's, which does not change; it
  counts the clocks, and those change. A triangle thinner than a pixel must be among them,
  for the long way.
- The whole check, the eight seeds, the board's check in the four formats, and triangles a
  second before and after.

*What came after this, the same day: `attribute-reciprocal.md`, which takes the divisions out
of attribute setup altogether: one reciprocal of the area a triangle, and the attributes
through a pipeline of multipliers, 64 clocks for all seven. The module described above is no
longer in the design, and neither is the bounded division: `div_serial` keeps its short start,
with no user. The list, its places and the order of the attributes are as described here.*
