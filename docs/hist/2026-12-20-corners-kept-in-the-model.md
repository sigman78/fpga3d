# Vertex buffer and indexed drawing, step 1: the design, the model and the library

*2026-12-20 · Python only, no hardware · `docs/vertex-buffer.md`,
`sim/models/raster_model.py`, `sw/host/raster.py`*

The last of the four stages towards sending triangles as vertices. Until now every triangle
brought its three vertices along. Now the FPGA is to have a vertex buffer, and a triangle is
three indices: triangle lists, strips and fans, as on any graphics hardware of the late
nineties. This step is the design and its definition in Python.

## The decision

The user's goal for the session: "real tri-list submission including stage 4 to best of
your knowledge". The choices are therefore mine, and the design document gives each with
its reason. The ones that matter:

- **A vertex buffer of 256 vertices, 16 words each** (4 block RAMs), and indexed triangles:
  an index is two bytes on the line, a vertex with everything on is 22.
- **A vertex carries u, v and 1/w, not S, T and Q.** Until now the PC scaled Q
  for each triangle (the nearest vertex 2**31) and moved u and v by whole textures for each
  triangle. A vertex that six triangles share cannot carry six scalings. So the FPGA scales:
  it moves the three 1/w of a triangle left until the largest is just below 2**31, and
  multiplies u and v by that. One fixed scale for the whole scene was the other way; it
  leaves a far triangle with few bits (a unit of S is 1/128 of a texel at 4,096 times the
  nearest distance).
- **The FPGA sorts the vertices**, by y and then x: the order in which the library sends a
  list's vertices. So an indexed triangle gets the very words it gets in the `vertices`
  format, and what is drawn does not depend on the order of the indices.
- **Back-face culling by winding** (the far side of a solid) is in the FPGA, since the PC
  cannot cull a triangle out of the middle of a strip.
- **The LOD base stays the PC's** (decided in stage 3), one word a triangle, sent after
  the index that completes it.
- **Nothing else changes**: the edge setup and attribute setup modules and the engine take
  the list as before.

## How it works

Four registers: where the next vertex's word goes, the word, the primitive topology (list,
strip, fan, and what is culled), and the indices. `assemble` in the model makes the list of
per-vertex attributes from three vertices of the vertex buffer; the rest is stage 3.

The library has `Raster.load_vertices()` and `Raster.draw_indexed()`, and a fourth
submission format for `Raster.triangle()` ("indexed": three vertices of its own and their
three indices), so that everything that draws triangles can be run in this format.

## Numbers

- The model's tests: 214 pass. 50 of them run in four formats now, 14 run once (7 of those are
  new).
- A grid of 7 by 5 squares, 70 triangles, depth only: 631 words in the `vertices` format,
  357 as vertices in the vertex buffer and a list of indices, less as strips.

## What was checked

- **Every test of the model in the fourth format**: pixels, depth, colours, textures,
  perspective, mip levels, fog. All passed at the first run but three, which counted or
  compared the words sent.
- **The same picture in four formats**, write for write: 600 random triangles with colours and
  a texture without perspective.
- **The sort** against Python's, 20,000 times, with vertices in one row and at one position;
  "turned over" against the sign of the area.
- **The scaling and the products** against fractions, 5,000 triangles.
- **Strips and fans** against the same triangles sent one by one.
- **Culling** against the area's sign, 400 triangles; whole grids as strips, lists and
  fans, mirrored and not.
- **Perspective with shared vertices** against the surface's exact texel, 40 meshes up to
  3,000 times the nearest distance away.

## What went wrong

- **The first sort kept two vertices of one row in the order they came in.** The picture was
  the same as the lists' but the pixels of some triangles were written in another order,
  and the test that compares write for write said so. Sorting by x as well made the two
  formats the same, and made the result independent of the indices' order.
- **A strip winds the other way than I had it.** Its first triangle is top left,
  bottom left, top right. The model was right; my test's expectation was not.
- **Four tests of my own were wrong before the model was**: no depth buffer cleared, a grid
  that did not cover the surface, the same words written twice so that nothing "changed".

## What is not built

- No hardware. The module (`rast_prim_assembly`) and its wiring are the next two steps.
- The demo does not share vertices yet.

## Angles for a write-up

- Why a shared vertex cannot carry S, T and Q, and what a floating point exponent has to do
  with it.
- A tie-break that nobody would see in the picture, found by comparing the order of writes.
