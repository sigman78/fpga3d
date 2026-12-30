# Vertex buffer and indexed drawing: design

*2026-12-20. A plan, written before any model or hardware. Last of the four steps towards
sending triangles as vertices (`edge-setup.md` has the table). The user's word for it was
"real tri-list submission ... to best of your knowledge", so the choices below are mine, each
with its reason; none of them was asked back.*

*Where it stands: all four steps of "The order of work" are done, and the design on the
board takes indexed triangles (7 of 8 placements at 83.33 MHz). Measured on the board, a
grid of small triangles with everything on: 3,858 triangles a second in the `unindexed`
format, 13,208 as an indexed triangle list, 14,481 as triangle strips; with depth only
12,361, 28,128 and 49,555. What the building changed in this plan is marked "as built". The
write-ups: `hist/2026-12-20-corners-kept-in-the-model.md`, `hist/2026-12-20-gather-module.md`,
`hist/2026-12-20-corners-kept-wired-in.md`, `hist/2026-12-20-corners-kept-on-the-board.md`.
(2026-12-22: the format called `vertices` until then is `unindexed`, and bit 11 of the mode alone
turns triangle setup on. Triangle setup makes the triangle LOD too (GEO-18), and nothing but indices is written to `RAST_INDEX`: the
byte counts below, measured before, have a word a triangle more.)
(2026-12-30, version 3 of the registers: 1/w is a floating point number, and this is the only way to send a triangle. Where the text speaks of a parameter
list that the PC sends, of `unindexed` or of `pc_setup`, that was so until then.)*

After stage 3 (`attribute-setup.md`) a triangle on the line is three vertices, each with its
attributes, and one word for the triangle LOD. But every triangle still brings all three of its
vertices, and a vertex that six triangles of a mesh meet in is sent six times. In this stage
the FPGA keeps vertices in a memory of its own, the vertex buffer. The PC writes a vertex
there once, and then draws triangles by saying which three: an index for a vertex, two bytes.
Triangle lists, strips and fans are then what they are everywhere else, runs of indices.

## What it is for

**Fewer bytes for meshes.** A vertex with everything on is 11 words, 22 bytes; an index is 2.

    with everything on (shading, texture, perspective, mip levels)   bytes a triangle
    stage 3: three vertices and the triangle LOD                     73
    indexed, nothing shared (3 vertices, 3 indices, the triangle LOD) 74 + the blocks' headers
    a long strip: one vertex, one index, the triangle LOD            26
    a grid of squares, each vertex loaded once                       17  (half a vertex, 2 indices, the triangle LOD)

At 3 Mbaud (300,000 bytes a second) that is 4,110 triangles a second for stage 3 and about
11,500 for a strip, 17,600 for a grid, if the drawing keeps up: triangle setup is 2,000
clocks a triangle with everything on, 41,000 triangles a second at 83.33 MHz, so for small
triangles the line is still what is slow.

As built, counted by the model for a frame of the demo (three solids and the floor, with
everything on): 1,346 bytes in the `unindexed` format, 1,303 indexed. The demo's solids have
flat faces, and a vertex of a cube has another colour and other texture coordinates on
each face it is in: little is shared. With a ball of 80 faces as the third solid it is
3,536 against 2,179, and with one of 320 faces 10,982 against 6,739. There the indices
themselves are the larger part (three and a triangle LOD for each triangle), and strips
would cut them to a third; the library draws strips but does not find them in a mesh.

Measured on the board for a grid of 16 by 16 vertices with everything on: 73.1 bytes a
triangle in the `unindexed` format, 20.6 as an indexed triangle list, 16.9 as triangle strips
(the estimates above: 73, 17 for a grid; the difference is the blocks' headers and the LOD
bases). In triangles a second: 3,858, 13,208 and 14,481. As an indexed triangle list the
line is all but full again; as strips it is four fifths full and the FPGA busy a third of
the time, and what holds it back is most likely the link's wait for a reply every 4,096
bytes (`hist/2026-12-20-corners-kept-on-the-board.md`).

**The PC no longer has to know a triangle.** It sorts no vertices, scales no Q, moves no u.
A vertex's attributes are that vertex's alone, whoever uses it.

## What a vertex in the vertex buffer is

A place in the vertex buffer, a memory of 256 places, 16 words each, of which 11 are in use:

    word  what
    0     x, in sixteenths of a pixel, signed                  (as in an `unindexed` list)
    1     y, the same
    2     depth, 0 to 65535
    3     red in the upper half, green in the lower            (with shading)
    4     blue in the lower half, alpha in the upper
    5, 6  u in texels, 32 bits, 16.16, signed, low half first  (with texture)
    7, 8  v, the same
    9, 10 1/w, a 32-bit floating point number, low half first  (with texture and perspective; or without
                                                                texture, with colour in perspective)

256 vertices are 4,096 words, four block RAMs of the 208 the chip has (150 are in use).

**Words 9 and 10 are 1/w, not the distance w** (what Direct3D of the time called rhw and Glide oow), as a
floating point number of 32 bits (IEEE 754), in any unit: it is the vertex's own and depends on no other vertex. It is what the FPGA interpolates as Q, only not yet scaled
for a triangle. The sign is not looked at, and with exponent 0 it is 0. (Until 2026-12-30 it was a whole number: 2**31 times a
distance that the PC picked, the nearest that anything might be, divided by the vertex's distance.) And u and v are plain texels, not yet divided by anything.

## What the FPGA does with three of them

For a triangle of the vertices with indices i, j, k, in the order the indices came:

1. **Sort** the three from top to bottom by y, and two with the same y from left to right
   by x: the order in which the library sends a parameter list's vertices today. (Three
   comparisons.) So what is drawn does not depend on the order of a triangle's indices, and
   a triangle drawn this way gets the very words it gets as a parameter list in the
   `unindexed` format.
2. **Copy** x and y, depth and the colour words into the places a list in the `unindexed`
   format has them in (0 to 5, 19 to 21, 25 to 30).
3. **Texture without perspective**: copy u and v (places 43 to 54).
4. **Texture in perspective**: make S, T and Q.
   - Q is the mantissa of 1/w: with its first 1 at bit 30 where the exponent is the largest of the three, and
     moved to the right by as much as the exponent is less for the others (31 bits at most, and then it is 0). The bits
     moved out are dropped. So the nearest vertex's Q is between 2**30 and 2**31, wherever in the
     scene the triangle is. (Until 2026-12-30 the three were moved left together, a bit a clock, until the largest was there.)
   - S = u * Q / 2**28 and T = v * Q / 2**28, rounded to the nearest (halves up), the low
     32 bits. That is today's S (u/w in the PC's scale) as a whole number of 1/65536.
   - They go to places 43 to 60.
   With colour in perspective (`RAST_MODE` bit 14, since 2026-12-22, `perspective-colour.md`) the colours are not copied
   in step 2 but made here too: the part, 0 to 255, times 2**20 times Q / 2**28, to places 25 to 42, and alpha's to 74 to 79. 12 clocks more
   a triangle, 18 with alpha; without texture 29 or 35, and a clock for each bit that 1/w is moved.
5. **The triangle LOD**, which the PC sent with the triangle until 2026-12-22, goes to place 61; it is made beside edge
   setup now (`triangle-lod.md`).
6. Then everything is as for a list in the `unindexed` format that has just got its last
   word: edge setup, attribute setup, the drawing. Neither of the two modules is touched.
   (Since 2026-12-30 the places are not those of the parameter list itself but the same numbers in memories beside the units that
   read them, so that this goes on while the triangle before is in setup: `hist/2026-12-30-setup-in-two-stages.md`.)

About 40 clocks for the copying, up to 120 with perspective (the shifting is a bit a clock,
a product with its reading and writing takes seven clocks, there are six). Against the 2,000
clocks of edge setup and attribute setup that is little.

As built: 25 clocks from the write with depth only, 31 with colours, 44 with u and v as
well, and in perspective 90 to 120. (With two textures, `two-textures.md`, 12 more, or 36 in
perspective.) Two of them are registers that timing asked for: one
after the bus, one after the vertex buffer.

**Culling.** A solid's far side is made of triangles that face away, and the PC has culled
them until now by looking at each triangle. With strips it cannot cull one out of the
middle. So the FPGA can: edge setup works out the sign of the triangle's area anyway (it is
the list's word 0), the sort knows whether it swapped an odd number of vertices, and a strip
knows whether this is an odd triangle. Together they give the triangle's winding on the
screen, with its vertices in the order they were sent, and a triangle with the unwanted
winding is culled (nothing is drawn or counted). Until 2026-12-21 that was after edge setup,
150 clocks; since then edge setup itself ends such a triangle as soon as it has the sign of
the area, ten clocks in, with no word written (`hist/2026-12-21-early-cull.md`).

Until 2026-12-30 there were triangles sent by themselves on `RAST_PARAM`. One of those was culled by the library, `triangle(cull=)`, by
the same rule, and then not sent: the PC
sorted such a triangle's vertices from top to bottom before it sent them, so the order they
were given in never arrived.

## What changes for the PC: four registers

    +0x44 RAST_VTX_ADDR   write [7:0]: the index of the vertex that the next word written
                          to RAST_VTX_DATA is the first word of
                          read  [7:0] that index, [11:8] the word within the vertex
    +0x48 RAST_VTX_DATA   write [15:0]: the next word of a vertex. The words a vertex has
                          go by the mode at the time, like a list's: x, y, depth; with
                          shading the two colour words; with texture u and v; with texture
                          and perspective 1/w. After a vertex's last word comes the next
                          vertex's first (after vertex 255, vertex 0).
    +0x4C RAST_PRIM       [1:0] the primitive topology, how indices make triangles: 0 every
                                three are one (a triangle list); 1 each with the two before
                                it (a triangle strip); 2 each with the one before it and
                                the first (a triangle fan); 3 as 0
                          [2]   back-face culling: cull triangles by their winding
                          [3]   which: 0 those that go clockwise on the screen, 1 those
                                that go counter-clockwise
                          A write is a primitive restart: the indices before it are
                          forgotten.
    +0x50 RAST_INDEX      write [7:0] the index of a vertex; [15] primitive restart with
                          this one (a new strip or fan without a write to RAST_PRIM). The
                          index that completes a triangle starts it.

A block of words written to RAST_VTX_DATA is many vertices; a block written to RAST_INDEX is
a strip.

Since 2026-12-29 they do not wait for the drawing before them, as every other write to the
rasteriser does (`hist/2026-12-29-setup-overlaps-drawing.md`): a vertex waits until primitive
assembly has read the triangle before it, `RAST_PRIM` and an index until that triangle has gone on to
edge setup, for which the one before that must have begun to be drawn (since 2026-12-30, `hist/2026-12-30-setup-in-two-stages.md`;
until then: until the triangle before was set up and its drawing had begun). As built, the rasteriser is also busy for two clocks after every word written to `RAST_INDEX`
that starts no triangle: the word is looked at in the clock after its write.
(What had kept this from being done at first: it puts the register's address into the path of
`bus_ready`, which is among the slow ones. It did. Now which of the three kinds a register is comes
out of flip-flops beside the address: `rtl/rast/rast_write_kind.sv`.)

What a vertex in the vertex buffer holds before it has been written is not defined (a block
RAM, not cleared by reset). A vertex written with shading off has no colour words: drawing
it with shading on takes what was there before.

## What the PC still does

- Projects vertices to the screen and to the range of 1/w.
- Keeps u and v within 2,048 texels of 0 at every vertex that is drawn in perspective, and
  the distances within a triangle within 4,096 of each other (both as today; but today the
  library moves u and v by whole textures for each triangle, and with a vertex buffer it
  cannot, since a vertex has one u for all its triangles. The program that makes the mesh
  has to keep them near 0).
- Keeps every vertex's 1/w at 2**31 or below: nothing nearer than the picked distance.

## How precise

The rule of stage 3 holds: an interpolant's words are exact for the per-vertex values as
they are in the list, and the list's words are now made by the FPGA from the words of the
vertices in the vertex buffer. For depth, colour, and u and v without perspective they are
copies. In perspective:

- Q has as many bits that count as 1/w has: 31 at the picked distance, 19 at 4,096 times
  that. The division per pixel uses 16 (`rast_persp`).
- S and T are rounded once more than today, by half a unit of 1/65536 of today's S: with Q
  at 2**30 or more that is under 2**-17 of a texel.
- The nearest vertex's Q is between 2**30 and 2**31 and not exactly 2**31: at worst one
  bit less for what is interpolated. The triangle LOD is made of the same Q.

So a triangle far away is drawn as precisely as one close by, which one fixed scale for the
whole scene would not give: with Q at 2**19 all over a far triangle, a unit of S is 1/128
of a texel and the gradients' rounding shows.

## The model first

As in stages 2 and 3, `sim/models/raster_model.py` gets all of it first and is the
definition: the vertex buffer, the four registers, the sort, the scaling, the products,
the culling. (The library's calls named here are gone since 2026-12-30: programs use `sw/host/gpu.py`, or
`Raster.draw_batch()` and `Raster.send_batch()`; the tests of this hardware keep the old ones, in
`sim/models/vertex_buffer.py`.) The library gets `Raster.load_vertices()` (write vertices),
`Raster.draw_indexed()` (indices, as a triangle list, strip or fan) and one more submission
format for `Raster.triangle()`, "indexed": three vertices written and their three indices,
with nothing shared, so that every test and the board check that draw triangles can run in
this format too.

## The order of work

1. Model and library; the model's tests (the sort against Python's, the products against
   fractions, strips and fans against the same triangles sent one by one, culling against
   the area's sign).
2. The module (`rast_prim_assembly`): a test bench with the vertex buffer, against the model
   word for word; deliberate faults.
3. Wired into `rast_regs`; the rasteriser's tests in a fourth format; the system test. Done,
   with the timing: 7 of 8 placements at 83.33 MHz, after three changes for it
   (`hist/2026-12-20-corners-kept-wired-in.md`).
4. Bitstream, board: the check in all four formats, the demo with a mesh that shares its
   vertices, triangles a second measured. Done
   (`hist/2026-12-20-corners-kept-on-the-board.md`).

## What this does not do

- No more than 256 vertices in the vertex buffer. A mesh with more is sent in parts that
  share an edge's vertices twice.
- No clipping: a triangle that reaches in front of the eye is still the PC's to cut.
- No transform or lighting in the FPGA: vertices arrive on the screen, lit. (Classic
  "pre-T&L" hardware, which this now is, stopped here too.)
