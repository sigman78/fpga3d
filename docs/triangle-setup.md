# Triangle setup

How three vertices in the vertex buffer become a triangle that the rasteriser can walk. All of it is in the FPGA: the PC sends vertices
that are transformed, clipped and lit, and then indices.

![Triangle setup](diagrams/setup.svg)

`sim/models/raster_model.py` defines every word that is made here (`assemble`, `edge_setup_words`, `attr_setup_words`, `triangle_lod_word`),
and this document says why it is these sums. The tests hold the hardware to the model, bit for bit, and the model to
`sim/models/exact_setup.py`, which works from the definitions, in fractions.

Below, a, b and c are the vertices from top to bottom, positions count sixteenths of a pixel, y goes down, and `>>` rounds down, for
negative numbers too.

## The vertex buffer

256 vertices of 16 words of 16 bits, in four block RAMs:

| Word | What | When the mode has it |
| --- | --- | --- |
| 0, 1, 2 | x and y, signed; depth, 0 to 65535 | always |
| 3, 4 | red (upper half) and green; alpha (upper half) and blue | shading; alpha counts only with vertex alpha |
| 5..8 | u, v: texels in 16.16, signed, 32 bits each, low half first | texture |
| 9, 10 | 1/w, a 32-bit floating point number, low half first | perspective, with texture or colour in perspective |
| 11..14 | u2, v2, like u and v | two textures |

- **`RAST_MODE` says which words a vertex has**, when it is written and again when it is drawn. Nothing checks that the two agree: a vertex
  written without colour and drawn with shading has whatever was in those words, also after a reset.
- **A vertex's words depend on that vertex alone,** so any number of triangles can share it.
- x and y may be up to 2,047 pixels either way from the surface's corner.

The registers: [command-stream.md](command-stream.md). How a mesh is cut into batches: [graphics-api.md](graphics-api.md).

## Indices

A word written to `RAST_INDEX` has a vertex's index in bits 7:0 and a primitive restart in bit 15. The index that completes a triangle
starts it. `RAST_PRIM` has the topology:

| Topology | A triangle is | What stays for the next |
| --- | --- | --- |
| list | every three indices | nothing |
| strip | an index and the two before it | the last two |
| fan | an index, the one before it, and the first | the first and the last |

A restart drops the indices so far, and the word that carries it is the first of what follows. A write to `RAST_PRIM` is a restart too. In a
strip every second triangle has the other winding; the FPGA keeps count of that, from the restart on.

## Primitive assembly

`rtl/rast/rast_prim_assembly.sv` reads three vertices and makes the words that the later units start from.

**Sorting:** by y, then by x; two at the same place stay in the order of their indices. So what is drawn does not depend on the order of a
triangle's indices. The sort also says whether it turned the winding over (`swapped`: an odd number of pairs changed places).

**Without perspective** depth, colours, u and v are copied.

**In perspective** u and v do not change evenly across the screen, but u/w, v/w and 1/w do. These are interpolated, as S, T and Q, and each
pixel divides: u = 4096 * S / Q texels ([texturing.md](texturing.md)).

    Q = the mantissa of 1/w: its first 1 at bit 30 if its exponent is the largest of the three,
        else moved right by the difference of the exponents (31 places at most: then it is 0)
    S = (u * Q + 2**27) >> 28          T, S2, T2 the same way of v, u2, v2; the low 32 bits

- **Any unit of 1/w will do.** One factor on S, T and Q together falls out in the division, so only the ratios of a triangle's three count.
  Assembly picks the factor for each triangle by itself, a power of two. The sign is not looked at, and an exponent of 0 is the number 0.
- **Q is made as large as it can be:** the nearest vertex's is from `2**30` to below `2**31`, wherever in the scene the triangle is. A unit of S
  is 4096 / Q texels, so at most `2**-18` there. With one scale for a whole scene a far triangle might have a Q of `2**19`, and
  gradients rounded to 1/128 of a texel.
- **u and v are within 2,048 texels of 0** in perspective, which the library sees to. S is then below `2**30` at a vertex.
- **20 significant bits of 1/w are enough,** and the library rounds to that (`one_over_w` in `sw/host/raster.py`); the FPGA takes all 24. A
  pixel's division uses 16 bits of Q and gives sixteenths of a texel. On a floor of 4,096 texels, at depths from 1 to 1000, 20 bits are at
  most 0.001 texels off and 16 bits 0.024 (2026-12-30, table in [archive/draw-calls.md](archive/draw-calls.md)).

**Colour in perspective** (`RAST_MODE` bit 14): each colour, and vertex alpha, becomes C = (c * `2**20` * Q + `2**27`) >> 28. That is c * Q / 256,
below `2**31` for c up to 255. A pixel divides it by Q ([colour-and-alpha.md](colour-and-alpha.md)).

## The parameter list

Setup makes a list of 80 words of 16 bits for a triangle. Assembly's words have places with the same numbers, but in other memories (see
"Two stages").

| Place | From primitive assembly, at a, b, c | In the parameter list |
| --- | --- | --- |
| 0..3 | 0..5: x and y | bit 0 of word 0 the direction; first row; rows along the first short edge; along the second |
| 4..8, 9..13, 14..18 | | the edges a to c (the long one), a to b, b to c: x in the first row, step, e, n, d |
| 19..24 | 19..21: depth | depth |
| 25..42 | 25..30: the colour words; or 25..42: C | red, green, blue |
| 43..60 | S, T, Q (without perspective u, v) | S, T, Q |
| 61 | | the first texture's LOD (the second's goes to the engine beside the list) |
| 62..73 | S2, T2 | S2, T2 |
| 74..79 | C for alpha | alpha |

An attribute has six words: its start value, its gradient per row, its gradient per pixel, 32 bits each, low half first.

## Edge setup

`rtl/rast/rast_edge_setup.sv` makes words 0 to 18, with one multiplier and one serial divider (`rtl/common/div_serial.sv`, a bit a clock).

**Rows.** A row is drawn if its centre, 16 * row + 8, is at or below the top vertex and above the bottom one:

    first_row(y) = (y + 7) >> 4                     the first row whose centre is at or below y
    top    = max(first_row(a.y), 0)
    bottom = min(first_row(c.y), the surface's height)
    middle = first_row(b.y), held between the two   where the first short edge ends and the second begins

**Direction and area.**

    area = (b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y)

Above 0 the long edge is the left one and rows are walked to the right; below 0 the other way round (`left`). Without
its sign it fits 32 bits, for any positions.

**An edge** from P down to R, with dx and dy its extent, in its first row:

    p       = (P.x - 8) * dy + dx * (16 * row + 8 - P.y) + 16 * dy - 1
    x, e    = quotient and remainder of (p >> 4) by dy
    step, n = quotient and remainder of dx by dy
    d       = dy

x is the first pixel whose centre is at or to the right of the edge: its place at the row's centre, less 8, by 16, rounded up (which is what
16 * dy - 1 is for). For each row `rtl/rast/rast_edge.sv` adds step to x and n to e; when e reaches d, it takes d off and gives x one more
pixel. No row rounds anything, so no error adds up.

- **Left and right edges use the same formula.** The left one's x is the first pixel, the right one's the first pixel not drawn. So a centre
  exactly on an edge belongs to a left edge or a horizontal top one, and two triangles that share an edge draw no pixel twice and leave none out.
- **The remainder counts in 1/dy of a pixel.** So e, n and d fit 16 bits as dy does, with no common divisor to be found. A row adds 16 * dx to
  p, so its lowest four bits never change, and p >> 4 loses nothing.
- **e and n are below d,** which `rast_edge` needs, as remainders of a division by d. The divider is proved (`formal/div_serial.sby`).
- **The divider takes no negative numbers,** and p and dx can be negative. So dy * 65536 is added to the dividend, which adds 65536 to the
  quotient: the 16 bits that are kept do not show it. So the division is 33 by 16 bits with a quotient of 17; the module's header says why
  that fits.
- **The step has 17 bits** for an edge a sixteenth of a pixel high. Word 5 has the lower 16; attribute setup gets all of them.
- An edge without rows gets five words of 0. So dy is never 0 in a division.

**Rejected** is a triangle without rows, or with its vertices on one line (area 0): no word is written, nothing is drawn or counted. A
triangle with rows but no pixel's centre in it is *not* rejected, and takes all of setup.

**Culled**, in the same way, is one with the unwanted winding, if `RAST_PRIM` bit 2 is on. In index order a triangle goes clockwise if the
area is above 0, turned over by `swapped` and again by a strip's every second triangle. Bit 3 at 0 culls the clockwise ones, at 1 the others.
Edge setup ends such a triangle when it has the area, ahead of all divisions. `gpu.py` culls on the PC and leaves this off.

## Attribute setup

`rtl/rast/rast_attr_setup.sv` lays a plane through an attribute's values va, vb, vc at the vertices. All are whole numbers of 1/65536.

    across = (vb - va) * (c.y - a.y) - (vc - va) * (b.y - a.y)
    down   = (vc - va) * (b.x - a.x) - (vb - va) * (c.x - a.x)       both with the other sign if the area is below 0
    along  = across * dx + down * dy

    per pixel = q(16 * across)
    per row   = q(16 * down) + step * per pixel
    start     = va + q(along)                       and 32768 more for depth and colour (not for C)

- **q(d) is d / area,** to the nearest. across / area is the change per sixteenth of a pixel to the right, down / area the same downwards.
- **dx, dy** go from a to the centre of the first pixel of the first row: the long edge's x there, or the one before it if rows are walked to
  the left.
- **per row** goes from one row's first pixel to the next row's, one row down and the long edge's `step` to the side. Where that edge takes
  its extra pixel, the engine adds "per pixel" once more. So one set of numbers does for the whole triangle.
- **The half unit** makes rounding of cutting: the drawing uses the upper 16 bits of depth and colour. The division rounds C.
- **The low 32 bits are kept, never a clamped number.** On a narrow triangle "per row" is the sum of two large numbers that nearly cancel. If
  both wrap around, the sum comes out right; if one is clamped, it does not.

### The area's reciprocal

`rtl/rast/rast_attr_recip.sv` divides once for a triangle, where ten attributes would need thirty divisions:

    n       = how far the area is moved left for its bit 31 to be set: 0 to 31
    inverse = (2**65 - 1) // (area << n)                34 bits, the top one set
    q(d)    = ((d * inverse >> (64 - n)) + 1) >> 1      all but one place, one added, the last place: to the nearest

- **34 bits are enough.** The inverse is too small by less than 1 in `2**33`. For a quotient below `2**32` either way that is less than half a
  unit. So q is the exact quotient to the nearest, or the whole number next to that towards 0, and never further off. (32 bits would cost
  the same: a multiplier block takes 17 without a sign, so it is two halves either way.)
- **The dividend is `2**65` - 1,** since `2**65` would give a 35th bit for an area that is a power of two. For all others the two give the same.

It begins when edge setup knows the area (`area_known`) and is ready before the edges are. If it were not, attribute setup would wait for it.

### The pipeline

![Attribute setup](diagrams/attr-recip.svg)

An attribute enters every six clocks: that is what its six words to read, its six products with the inverse's halves, and its six words to
write take, one a clock each. The order is depth, blue, green, alpha, red, S, T, Q, S2, T2, those that the mode has. (Red after the other
colours: its results have the places of the colours' vertex words, which would matter if both were in one memory.)

There are four multipliers: 33 by 18 bits for across and down, 50 by 18 for along, 68 by 17 for the inverse, 32 by 17 for the step; 11 blocks.
They are wide enough for any words at the vertices: across and down are below `2**49` either way, along is below `2**65.6`, and of the 102 bits
of d * inverse a result needs 33, from bit 64 - n on. The module's header has the reason for each width, and the clock of every register.

## The triangle LOD

A pixel's LOD is the log2 of how many texels a step of one pixel crosses. With mip levels on, `rtl/rast/rast_triangle_lod.sv` makes one number
for a triangle, right at its middle, and the engine adjusts it for each pixel's Q ([texturing.md](texturing.md)).

A step to the right changes u by (S' * Q - S * Q') / `Q**2`, times a constant; S' and Q' are the gradients. The triangle LOD is counted from a
fixed Q of `2**31`, so `Q**2` falls out, and the rest needs no division:

    m(i, j) = S_i * Q_j - S_j * Q_i                    for the pairs (a, b), (b, c), (c, a)
    n       = the sum of m(i, j) * (y_i + y_j - 2 * y_k), k the third vertex
            = 3 * area * (S' * Q - S * Q') at the middle, but for its sign

The same with T, and with x in place of y for a step down: six m, four n. Then

    most = the larger of the two sums of two squares: the n of S and T to the right; those down
    LOD  = 1/2 log2(most) + the places moved (below) - log2(area) + a constant

and half a level more unless filtering is trilinear (a pixel rounds down), and the LOD bias. The word is signed, in sixteenths of a level.

- **m is made in full,** 65 bits. S_i * Q_j and S_j * Q_i can be nearly the same: large texels, far from texture coordinate 0, at very different
  distances. Cut to 17 bits first, they put some triangles six levels off (`test_triangle_lod_in_whole_numbers`).
- **From there 17 bits and a sign are enough,** which one multiplier block takes. All m are moved right by the same number of places, so that
  the largest fits; then all n. What a small one loses does not count beside the largest.
- **An m of (Q_i + Q_j + 1) / 2 or less counts as 0,** since the rounding of S can make that much. Else a triangle with one texel all over
  could get a small mip level by chance. With nothing left the word is 0x8000, the lowest: level 0.
- **The constant,** -24408 in 1/512 of a level, is `512 * log2(16/3 * 2**12 * 2**-62) - 44`: 16 for sixteenths of a pixel, 3 for the middle, `2**12`
  for u = 4096 * S / Q, `2**-62` for Q squared. The 44 are half of the most by which the engine's own simple log2 of Q, taken twice, is too low.

Each texture has a unit of its own, with one multiplier. One unit for both would take longer than the rest of setup.

## Two stages

Primitive assembly is one stage, all the rest the other. While one triangle is in the second, the next is assembled, and the one before is
drawn: up to three are on their way (`rtl/rast/rast_regs.sv`).

- **Assembly's words go where they are read,** not into the parameter list, which still has the triangle before: positions into a register
  (`asm_xy`), attributes into a memory beside attribute setup, S, T and Q into memories in the LOD units. Each memory has two halves, one
  written while the other is read.
- **The hand-over** is one clock, `hand_over`: assembly is complete, and the triangle before has begun to be drawn, or was rejected. The halves
  change places, and edge setup starts.
- **A triangle that is set up waits for the drawing before it to end.** The engine takes the list with `start`: the next may overwrite it then.
- **Writes wait for what they would disturb:** a vertex until assembly has read the triangle before it, an index or `RAST_PRIM` until assembly
  is free, everything else until all is finished. So the state never changes under a triangle, and there is one copy of it.
- **Edge setup has no stage of its own:** that would take a second copy of the edges' words, the positions and the long edge's start.

## Clocks

From a unit's start to its `done`, as the modules' tests count them (with the clocks of those two, edge setup is 111 to 150):

| Unit | Clocks |
| --- | --- |
| Primitive assembly | 24 with depth only; colours 6 more, a texture 12, a second texture 12 |
| in perspective | 38 more with one texture, 62 with two; colour in perspective 12 more, 18 with alpha (without texture 29 or 35) |
| and there | 1 more for each place that a 1/w is moved, 0 to 31 |
| Edge setup | 148; 109 if a short edge has no rows; 9 if culled or on one line; 4 if it has no rows |
| Reciprocal | 38 to 69, beside edge setup; it starts 9 clocks into it |
| Triangle LOD | 114, beside edge setup and the start of attribute setup |
| Attribute setup | 28 for depth, 6 for each attribute more: 64 with colour, S, T and Q, 82 with all ten |

So assembly takes 80 clocks with colours and a texture in perspective, 134 with everything. In a row of small triangles each takes as long as
the slower stage, which is the second but where most are culled: edge setup, attribute setup, and about six clocks from unit to unit. With
depth only and a horizontal edge that is 143. Most of edge setup is its divisions, 17 clocks each, two an edge. Measurements:
[performance.md](performance.md).

## What precision is promised

| What | Promise |
| --- | --- |
| Which pixels a triangle has | exact, always |
| Each of an attribute's three quotients | the exact one to the nearest, or the whole number next to it towards 0: within 1/65536 |
| Start; gradients | within 1/65536; per row also `step` times what the gradient per pixel is off |
| Q; S, T and C at a vertex | rounded down; to the nearest |
| Triangle LOD | within 2/16 of a level |

"Exact" is the plane through the values that attribute setup is given, so in perspective through S, T, Q and C as assembly rounds them.
**Nothing is promised for the attributes of a triangle whose gradients do not fit 32 bits:** one thinner than a pixel, with a few pixels or
none. Model and hardware still agree on its words.

## Where it came from

- [archive/vertex-buffer.md](archive/vertex-buffer.md): vertex buffer, topologies, primitive assembly.
- [archive/edge-setup.md](archive/edge-setup.md): the edges; why gradients, and not weights at each pixel.
- [archive/attribute-setup.md](archive/attribute-setup.md): the plane's arithmetic, with divisions.
- [archive/attribute-reciprocal.md](archive/attribute-reciprocal.md): the reciprocal and the pipeline.
- [archive/triangle-lod.md](archive/triangle-lod.md): how many bits the LOD needs.
- [archive/draw-calls.md](archive/draw-calls.md): 1/w as the vertex's own; two stages (step 3).
- [hist/2026-12-20-precision-rule.md](hist/2026-12-20-precision-rule.md): what has to be exact.
- [hist/2026-12-30-one-triangle-format.md](hist/2026-12-30-one-triangle-format.md): 1/w as a float; the exact reference for the tests.
- [hist/2026-12-30-setup-in-two-stages.md](hist/2026-12-30-setup-in-two-stages.md): frames with and without the second stage.
