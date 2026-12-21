# Vertex buffer and indexed drawing, step 3: wired in, and the timing that it cost

*2026-12-20 · simulation and placement, not yet on the board · `rtl/rast/rast_regs.sv`*

The third of four steps of `docs/vertex-buffer.md`. The register block has the vertex buffer
of 256 vertices, the four registers (`RAST_VTX_ADDR`, `RAST_VTX_DATA`, `RAST_PRIM`,
`RAST_INDEX`), the module of step 2, and the rule for back-face culling. A triangle is now
three indices of two bytes, and a vertex that six triangles meet in is sent once.

## The decision

Under the user's goal for the session ("real tri-list submission including stage 4 to best
of your knowledge"), so the choices are mine:

- **An indexed triangle is a list of three vertices with their attributes, made in the
  FPGA**, and runs through the edge setup and attribute setup of stages 2 and 3 untouched,
  whatever mode bits 11 and 12 say. One flip-flop (`indexed`) says that the list in the two
  setups came that way.
- **Culled after edge setup**, which has the sign of the area: 111 to 150 clocks
  for a triangle that is not drawn, and no change to that module.
- **A word written to `RAST_INDEX` is looked at in the clock after its write**, and the
  rasteriser is busy for two clocks after every such word (below: timing). A UART byte is
  277 clocks.
- **The demo's solids share their vertices** where triangles are indexed, and a ball of 80
  or 320 faces is there to show what that is for (`raster.py demo --ball`).

## How it works

    RAST_VTX_DATA word  ->  register  ->  vertex buffer (4 block RAMs: 256 x 16 words)
    RAST_INDEX word     ->  register  ->  first, second, (third: a triangle)
                                            list: every three     strip: the last two go on,
                                            fan: the first and the last go on      turned over
    a triangle  ->  rast_prim_assembly (25 to 120 clocks)  ->  register  ->  the parameter list
                ->  rast_edge_setup  ->  culled?  ->  rast_attr_setup  ->  the drawing

Culling: edge setup gives the winding of the sorted vertices; the sort says whether it
turned the triangle over; a strip says whether this is one of its every second triangles.
The three together are the winding in index order.

## Numbers

- **Timing, eight placements: 7 of 8 meet 83.33 MHz, 83.0 to 93.0 MHz, middle 90.1** (the
  default seed, 7: 85.3). Before this stage: 7 of 8, 82.4 to 94.2. The one that fails does so
  on the engine's old path, not on anything new.
- **+593 flip-flops, +594 LUT4, +99 carry cells, +4 multiplier blocks, +4 block RAMs**: now
  12,713 FF, 13,111 LUT4, 20 multipliers, 154 block RAMs.
- A write behind an indexed triangle of six pixels waits 452 clocks (with colours
  1,208): 25 more than behind the same triangle in the `vertices` format. Behind a rejected
  one 36, behind a culled one 136.
- **Bytes on the line for a frame of the demo** (three solids, the floor; shaded, textured,
  in perspective, with mip levels; the model's count):

      the third solid            gradients    positions    vertices         indexed
      20 faces                       2,306        1,838       1,346           1,303
      a ball of 80 faces             6,176        4,928       3,536           2,179
      a ball of 320 faces           19,334       15,434      10,982           6,739

  The solids with flat faces share little (a vertex of the cube has another colour and
  other texture coordinates on each face it is in), so for them it is no gain. A ball's
  vertex is the same in five or six faces. A ball of 320 faces is 162 vertices (3,564 bytes)
  and 320 triangles of three indices and an LOD base (2,560): the indices are then the
  larger part, and strips would cut them to a third. Nothing makes strips of a mesh yet.

## What was checked

- **The rasteriser's 31 tests in a fourth format**, every triangle as three vertices in the
  vertex buffer and their indices, against the model write for write, read for read, counter
  for counter.
- **A new test, in all four formats** (`indexed_triangles`): a grid whose vertices are
  loaded once, as strips, as a list and as fans, in six modes; culled with one winding and
  the other; primitive restart by `RAST_PRIM` and by bit 15; rejected triangles; vertices of
  any words drawn in any mode with any indices; lists of the other three formats in between;
  a list begun and cut short by an indexed triangle; each mode's words of a vertex; how long
  writes wait; a reset at twelve places.
- **91 deliberate faults in the wiring: 85 stopped by a test.** The other 6 change nothing
  that can be seen from outside, each for a reason that can be said (below). The faults go
  into a copy of the design, so the repository's file is never a faulty one.
- The system test draws its textured rectangle as a fan of four vertices in the vertex
  buffer, through the serial link's bytes.
- The model's tests: 215. The demo's scene indexed against the same sent in the `vertices`
  format: the same triangles and pixels; without a texture the same picture.
- Lint clean.

## What went wrong

- **Timing fell to 4 of 8 placements**, and it took three changes to get it back:
  1. The vertex buffer gives a word late in the clock, and the word went straight on
     into the list's write register. Now a register in between (a clock more a triangle).
  2. The bus's write to `RAST_INDEX` was decoded and acted on in one clock, far from where
     the bus comes from. Now the word waits in a register for a clock. That is the two busy
     clocks after each index.
  3. Then all four failures were one old path: the mode's bit for perspective, from the
     register block into the engine's division, ten levels of logic. The bit had got new
     users in the register block, and one flip-flop cannot be near both. The engine now has
     its own copy, a clock late, which is safe: the engine starts two clocks after the
     write that starts it at the earliest.
  4. And then the bus's decoding into the list's write register, an old path too. What a
     word is and where it goes are now taken every clock, and only "there is a word" waits
     for the decoding.
- **Eleven faults passed at the first run of the fault list.** Five showed holes in the new
  test: nothing wrote to `RAST_PRIM` while a triangle waited for its LOD base; no list
  was cut short by a triangle with an LOD base; no triangle with an LOD base came
  after a list; no vertex was half written at a reset; culling was not on at a
  reset. The test has them now.
- **Six faults cannot be seen**, so they are not counted as stopped: the three indices in
  another order with the same winding (the sort puts them in order); three
  registers that reset clears and that are set again before they are read; the LOD base
  taken from every index (the last word written is the LOD base); the word not held
  while it is looked at (nothing reads it later).
- **My test's own mistakes**: a fan that went on into the next indices; a count of pixels
  (9, not 10); bounds for waits that I had guessed.
- **The first try at sharing in the demo sent more bytes than not sharing**: all faces of
  every solid, for the FPGA to cull. Vertices of the far side are bytes too. Now only a
  solid that really shares (fewer vertices than faces) goes whole.

## What is not built

- Not on the board yet: step 4.
- No proof for the wiring: the tests against the model are what there is.
- Strips of a mesh are the program's to make; the library draws them but does not find them.

## Angles for a write-up

- An index buffer in 600 flip-flops: what "vertex buffer, index list, cull mode" are when
  you build them.
- Timing: the new logic was not what was slow. It moved an old register away from its old
  neighbour.
- Mutation testing by hand: of the faults that passed, half were holes in the test and half
  were registers that did nothing.
