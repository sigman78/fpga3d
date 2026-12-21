# Vertex buffer and indexed drawing, step 4: on the board, with stage 3

*2026-12-20 · measured on the ULX3S 85F · bitstream of seed 7, 85.3 MHz*

The last step of `docs/vertex-buffer.md`, and the board part of `docs/attribute-setup.md`
that had waited for it: one bitstream with both. The board takes a triangle in four
submission formats now: `gradients` (edge parameters), `positions` (vertex positions),
`vertices` (vertices with their attributes) and `indexed` (indices into its vertex buffer).

## The decision

Under the user's goal for the session ("real tri-list submission including stage 4 to best
of your knowledge"), so the choices are mine:

- **One loading of the board for both stages.** The board is shared with another project's
  session, which was asked first and said "ok, free"; loaded into the FPGA's SRAM, not
  the flash; told "done, free" afterwards.
- **The board's check draws shared meshes too** when it sends indexed triangles: 3 to 12
  vertices in the vertex buffer with any of colours, texture coordinates and distances, and
  a list, a strip or a fan of any of their indices, some with one winding culled. Before,
  the indexed check was three vertices of its own for every triangle, which shares nothing.

## Numbers (all measured on the board)

**The check against the model**: all four formats, 5 rounds each and the drawn textures:
every pixel the model's. Indexed with shared meshes: 12 rounds, 2,019 triangles, the same.
The link's test and the memory's self-test (2 passes of 16 M words): ok.

**Triangles a second**: a grid of 16 by 16 vertices, 450 triangles of about 7 pixels a
side, off screen, twelve times over (`scripts/bench_grid.py`):

    what is on                      as vertices           indexed, a list      indexed, strips
    depth only                         12,361  (23.0)        28,128  (9.5)        49,555  (5.8)
    colours                             8,135  (35.0)        23,585  (11.7)       27,985  (8.0)
    colours, texture                    4,784  (59.1)        17,262  (16.3)       17,256  (12.6)
    and perspective, mip levels         3,858  (73.1)        13,208  (20.6)       14,481  (16.9)

In brackets: bytes a triangle on the line. With everything on that is 3.8 times as many
triangles a second as stage 3 gives, and with depth only 4 times. (Stage 2, vertex
positions with the PC's gradients, measured 2,215 to 2,716 with everything on.)

What is slow now (triangles a second times bytes a triangle): in the `vertices` format the
line is full in every row, 282,000 to 285,000 of its 300,000 bytes a second. As an indexed
list it is all but full again, 267,000 to 281,000: fewer bytes, as many more triangles.
As strips it is full with depth only (287,000) and not with colours or a texture (217,000
to 245,000), and there the FPGA is not full either (busy 37 to 45 % of the time), nor the
PC: the library alone, with no board, makes eight times as many triangles a second and
more. What is left is the link, which stops and waits for a reply every 4,096 bytes so as
not to overrun the FPGA's buffer. That is my reading of the numbers (they repeat to within
a few triangles a second from run to run); it was not measured by itself.

**The demo** (three solids, the floor, the band; everything on), 600 frames each:

    the third solid        triangles    bytes a frame           frames a second
                           a frame      vertices  indexed       vertices  indexed
    20 faces                  20.6       1,602       1,229       59.5        59.5
    a ball of 80 faces        48.6       3,624       2,413       59.5        59.5
    a ball of 320 faces      158        11,583       6,967       19.8        29.8

A frame every sixtieth is 4,900 bytes at most. The ball of 320 faces is a frame every
third sixtieth in the `vertices` format and every second indexed.

## What went wrong

- **I wrote "what is slow is the PC's Python" into three documents before I had timed
  it.** Timed alone, the library is eight times faster than the board's rate at the least.
  The documents say what the numbers say now.
- **`demo --ball` did not start**: the demo's argument was named `ball`, and hid the
  function `ball()` that makes the solid. No test runs the demo itself (the model's test
  runs what the demo draws with, not the demo); the board found it at once. Renamed.
- Nothing else: the four formats' checks and the shared meshes were right at the first run
  on the board.

## What is not built

- Strips are not found in a mesh: the demo's ball goes as an indexed triangle list. Its 320
  triangles are 2,560 bytes of indices and LOD bases a frame, and strips would be about
  a third of that.
- The LOD base is still the PC's, one for each triangle, and with texture it is now a
  large part of a triangle's bytes (2 of 6.9 in a strip).
- No more than 256 vertices in the vertex buffer; no clipping; no transform or lighting in
  the FPGA.

## Angles for a write-up

- From 73 bytes a triangle to 17 without changing what a triangle is.
- When the line stops being what is slow, what is? Not Python, as I first wrote down.
- A shared board and two sessions: "ok, free" and "done, free".
