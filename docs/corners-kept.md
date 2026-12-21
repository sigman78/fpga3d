# Corners kept in the FPGA, triangles sent as their numbers: design

*2026-12-20. A plan, written before any model or hardware. Last of the four steps towards
sending triangles as corners (`edges-in-fpga.md` has the table). The user's word for it was
"real tri-list submission ... to best of your knowledge", so the choices below are mine, each
with its reason; none of them was asked back.*

*Where it stands: all four steps of "The order of work" are done, and the design on the
board takes triangles this way (7 of 8 placements at 83.33 MHz). Measured on the board, a
grid of small triangles with everything on: 3,858 triangles a second as corners with their
values, 13,208 as a list of numbers, 14,481 as strips; with depth only 12,361, 28,128 and
49,555. What the building changed in this plan is marked "as built". The write-ups:
`hist/2026-12-20-corners-kept-in-the-model.md`, `hist/2026-12-20-gather-module.md`,
`hist/2026-12-20-corners-kept-wired-in.md`, `hist/2026-12-20-corners-kept-on-the-board.md`.*

After stage 3 (`values-in-fpga.md`) a triangle on the line is three corners, each with what
is given at it, and one word for the level. But every triangle still brings all three of its
corners, and a corner that six triangles of a mesh meet in is sent six times. In this stage
the FPGA keeps corners in a memory of its own. The PC writes a corner there once, and then
draws triangles by saying which three: a number for a corner, two bytes. Lists, strips and
fans of triangles are then what they are everywhere else, runs of numbers.

## What it is for

**Fewer bytes for meshes.** A corner with everything on is 11 words, 22 bytes; a number is 2.

    with everything on (shading, texture, perspective, levels)       bytes a triangle
    stage 3: three corners and the level's word                      73
    kept corners, nothing shared (3 corners, 3 numbers, the level)   74 + the blocks' headers
    a long strip: one corner, one number, the level                  26
    a grid of squares, each corner kept once                         17  (half a corner, 2 numbers, the level)

At 3 Mbaud (300,000 bytes a second) that is 4,110 triangles a second for stage 3 and about
11,500 for a strip, 17,600 for a grid, if the drawing keeps up: set-up is 2,000 clocks a
triangle with everything on, 41,000 triangles a second at 83.33 MHz, so for small triangles
the line is still what is slow.

As built, counted by the model for a frame of the demo (three solids and the floor, with
everything on): 1,346 bytes as corners with values, 1,303 by numbers. The demo's solids have
flat faces, and a corner of a cube has another colour and another place in the texture on
each face it is in: little is shared. With a ball of 80 faces as the third solid it is
3,536 against 2,179, and with one of 320 faces 10,982 against 6,739. There the numbers
themselves are the larger part (three and a level's word for each triangle), and strips
would cut them to a third; the library draws strips but does not find them in a mesh.

Measured on the board for a grid of 16 by 16 corners with everything on: 73.1 bytes a
triangle as corners with values, 20.6 as a list of numbers, 16.9 as strips (the estimates
above: 73, 17 for a grid; the difference is the blocks' headers and the level's words). In
triangles a second: 3,858, 13,208 and 14,481. As a list of numbers the line is all but
full again; as strips it is four fifths full and the FPGA busy a third of the time, and
what holds it back is most likely the link's wait for a reply every 4,096 bytes
(`hist/2026-12-20-corners-kept-on-the-board.md`).

**The PC no longer has to know a triangle.** It sorts no corners, scales no Q, moves no u.
What is given at a corner is that corner's alone, whoever uses it.

## What a kept corner is

A place in a memory of 256 places, 16 words each, of which 11 are in use:

    word  what
    0     x, in sixteenths of a pixel, signed                  (as in a list from corners)
    1     y, the same
    2     depth, 0 to 65535
    3     red in the upper half, green in the lower            (with shading)
    4     blue in the lower half
    5, 6  u in texels, 32 bits, 16.16, signed, low half first  (with texture)
    7, 8  v, the same
    9, 10 w: how near, 32 bits, not signed                     (with texture and perspective)

256 corners are 4,096 words, four block RAMs of the 208 the chip has (150 are in use).

**w is "how near", not the distance**: 2**31 times a distance the PC picks, divided by the
corner's distance (what Direct3D of the time called rhw and Glide oow). The picked distance
is one for everything drawn, the nearest that anything may be; a corner there has 2**31, one
twice as far 2**30. It is what the FPGA steps as Q, only not yet scaled for a triangle. And u
and v are plain texels, not yet divided by anything.

## What the FPGA does with three of them

For a triangle of corners number i, j, k, in the order their numbers came:

1. **Sort** the three from top to bottom by y, and two with the same y from left to right
   by x: the order in which the library sends a list's corners today. (Three comparisons.)
   So what is drawn does not depend on the order of a triangle's numbers, and a triangle
   drawn this way gets the very words it gets as a list of values at the corners.
2. **Copy** x and y, depth and the colour words into the places a list of values at the
   corners has them in (0 to 5, 19 to 21, 25 to 30).
3. **Texture without perspective**: copy u and v (places 43 to 54).
4. **Texture in perspective**: make S, T and Q.
   - Q is w moved left by n bits, the same n for the three corners: as far as it goes with
     the largest of them still below 2**31 (n is 0 to 30; nothing is moved if one is 2**30
     or more). That is the scaling a triangle's Q got on the PC until now, to within a
     factor of two: the nearest corner's Q is between 2**30 and 2**31, wherever in the
     scene the triangle is.
   - S = u * Q / 2**28 and T = v * Q / 2**28, rounded to the nearest (halves up), the low
     32 bits. That is today's S (u/w in the PC's scale) as a whole number of 1/65536.
   - They go to places 43 to 60.
5. **The level's word**, which the PC sends with the triangle, goes to place 61.
6. Then everything is as for a list of values at the corners that has just got its last
   word: the edges' set-up, the values' set-up, the drawing. Neither of the two modules is
   touched.

About 40 clocks for the copying, up to 120 with perspective (the shifting is a bit a clock,
a product with its reading and writing takes seven clocks, there are six). Against the 2,000
clocks of the two set-ups that is little.

As built: 25 clocks from the write with depth only, 31 with colours, 44 with u and v as
well, and in perspective 90 to 120. Two of them are registers that timing asked for: one
after the bus, one after the memory of corners.

**Culling.** A solid's far side is made of triangles that face away, and the PC has left
them out until now by looking at each triangle. With strips it cannot leave one out of the
middle. So the FPGA can: the edges' set-up works out the sign of the triangle's area anyway
(it is the list's word 0), the sort knows whether it swapped an odd number of corners, and a
strip knows whether this is an odd triangle. Together they say which way round the corners
go on the screen as they were sent, and a triangle that goes the unwanted way is not drawn
(after the edges' set-up, 150 clocks; nothing is drawn or counted).

## What changes for the PC: four registers

    +0x44 RAST_CORNER_AT  write [7:0]: the number of the kept corner that the next word
                          written to RAST_CORNER is the first word of
                          read  [7:0] that number, [11:8] the word within the corner
    +0x48 RAST_CORNER     write [15:0]: the next word of a kept corner. The words a corner
                          has go by the mode at the time, like a list's: x, y, depth; with
                          shading the two colour words; with texture u and v; with texture
                          and perspective w. After a corner's last word comes the next
                          corner's first (after corner 255, corner 0).
    +0x4C RAST_KIND       [1:0] how numbers make triangles: 0 every three are one (a list);
                                1 each with the two before it (a strip); 2 each with the
                                one before it and the first (a fan); 3 as 0
                          [2]   leave out triangles by the way their corners go round
                          [3]   which: 0 those that go clockwise on the screen, 1 the others
                          A write begins anew: the numbers before it are forgotten.
    +0x50 RAST_DRAW       write [7:0] the number of a kept corner; [15] begin anew with this
                          one (a new strip or fan without a write to RAST_KIND). The number
                          that completes a triangle starts it, or, with texture and MIP
                          levels on, the word written here after it does: the level's
                          base for that triangle (signed, sixteenths of a level, as the
                          list's word 61).

A block of words written to RAST_CORNER is many corners; a block written to RAST_DRAW is a
strip. The mode's bits 11 and 12 do not matter for RAST_DRAW: a triangle drawn by numbers is
always set up from corners and values. A list sent to RAST_PARAM works as before, in all
three kinds. A design that has all this keeps the bits of RAST_KIND; an older one reads 0
there, which is how the library finds out.

Writes to all four wait for the drawing before them, as every write to the rasteriser does.
As built, the rasteriser is also busy for two clocks after every word written to `RAST_DRAW`
that starts no triangle: the word is looked at in the clock after its write.
(A corner could be taken while a triangle is being drawn, since the drawing no longer reads
the memory of corners. That would let the line run ahead by more than its 4,096 bytes of
buffer. Not done: it puts the register's address into the path of `bus_ready`, which is
among the slow ones, and the buffer is already 150 corners.)

What a kept corner holds before it has been written is not defined (a block RAM, not
cleared by reset). A corner written with shading off has no colour words: drawing it with
shading on takes what was there before.

## What the PC still does

- Projects corners to the screen and to the range of w.
- Works the level's word out, one logarithm a triangle (decided in stage 3 and kept: it is
  one word a triangle here as well). For that the library does the FPGA's sort and its
  scaling of Q again for the triangle, in whole numbers, which is cheap.
- Keeps u and v within 2,048 texels of 0 at every corner that is drawn in perspective, and
  the distances within a triangle within 4,096 of each other (both as today; but today the
  library moves u and v by whole textures for each triangle, and with kept corners it
  cannot, since a corner has one u for all its triangles. The program that makes the mesh
  has to keep them near 0).
- Keeps every corner's w at 2**31 or below: nothing nearer than the picked distance.

## How precise

The rule of stage 3 holds: a stepped value's words are exact for the corner values as they
are in the list, and the list's words are now made by the FPGA from the kept corner's. For
depth, colour, and u and v without perspective they are copies. In perspective:

- Q has as many bits that count as w has: 31 at the picked distance, 19 at 4,096 times
  that. The division per pixel uses 16 (`rast_persp`).
- S and T are rounded once more than today, by half a unit of 1/65536 of today's S: with Q
  at 2**30 or more that is under 2**-17 of a texel.
- The nearest corner's Q is between 2**30 and 2**31 and not exactly 2**31: at worst one
  bit less for what is stepped. The level's word takes the real Q into account (the PC
  works it out for the Q that the FPGA will have).

So a triangle far away is drawn as precisely as one close by, which one fixed scale for the
whole scene would not give: with Q at 2**19 all over a far triangle, a unit of S is 1/128
of a texel and the steps' rounding shows.

## The model first

As in stages 2 and 3, `sim/models/raster_model.py` gets all of it first and is the
definition: the memory of corners, the four registers, the sort, the scaling, the products,
the culling. The library gets `Raster.keep()` (write corners), `Raster.draw()` (numbers, as
a list, a strip or a fan) and a fourth way of sending for `Raster.triangle()`, "kept": three
corners written and their three numbers, with nothing shared, so that every test and the
board check that draw triangles can run this way too.

## The order of work

1. Model and library; the model's tests (the sort against Python's, the products against
   fractions, strips and fans against the same triangles sent one by one, culling against
   the area's sign).
2. The module (`rast_gather`): a test bench with the memory, against the model word for
   word; deliberate faults.
3. Wired into `rast_regs`; the rasteriser's tests a fourth way; the system test. Done, with
   the timing: 7 of 8 placements at 83.33 MHz, after three changes for it
   (`hist/2026-12-20-corners-kept-wired-in.md`).
4. Bitstream, board: the check all four ways, the demo with a mesh that shares its corners,
   triangles a second measured. Done (`hist/2026-12-20-corners-kept-on-the-board.md`).

## What this does not do

- No more than 256 kept corners. A mesh with more is sent in parts that share an edge's
  corners twice.
- No clipping: a triangle that reaches in front of the eye is still the PC's to cut.
- The level's word is still the PC's.
- No transform or lighting in the FPGA: corners arrive on the screen, lit. (Classic
  "pre-T&L" hardware, which this now is, stopped here too.)
