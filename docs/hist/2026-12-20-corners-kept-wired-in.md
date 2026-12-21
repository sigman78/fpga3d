# Corners kept in the FPGA, step 3: wired in, and the timing that it cost

*2026-12-20 · simulation and placement, not yet on the board · `rtl/rast/rast_regs.sv`*

The third of four steps of `docs/corners-kept.md`. The register block has the memory of 256
corners, the four registers (`RAST_CORNER_AT`, `RAST_CORNER`, `RAST_KIND`, `RAST_DRAW`), the
module of step 2, and the rule for leaving triangles out. A triangle is now three numbers of
two bytes, and a corner that six triangles meet in is sent once.

## The decision

Under the user's goal for the session ("real tri-list submission including stage 4 to best
of your knowledge"), so the choices are mine:

- **A triangle by numbers is a list of values at the corners made in the FPGA**, and runs
  through the two set-ups of stages 2 and 3 untouched, whatever mode bits 11 and 12 say.
  One flip-flop (`by_numbers`) says that the list in the set-ups came that way.
- **Left out after the edges' set-up**, which has the sign of the area: 111 to 150 clocks
  for a triangle that is not drawn, and no change to that module.
- **A word written to `RAST_DRAW` is looked at in the clock after its write**, and the
  rasteriser is busy for two clocks after every such word (below: timing). A UART byte is
  277 clocks.
- **The demo's solids share their corners** where triangles go by numbers, and a ball of 80
  or 320 faces is there to show what that is for (`raster.py demo --ball`).

## How it works

    RAST_CORNER word  ->  register  ->  memory of corners (4 block RAMs: 256 x 16 words)
    RAST_DRAW word    ->  register  ->  first, second, (third: a triangle)
                                          list: every three     strip: the last two go on,
                                          fan: the first and the last go on      turned over
    a triangle  ->  rast_gather (25 to 120 clocks)  ->  register  ->  the parameter list
                ->  rast_setup  ->  left out?  ->  rast_values  ->  the drawing

Left out: the edges' set-up says which way round the sorted corners go; the sort says
whether it turned the triangle over; a strip says whether this is one of its every second
triangles. The three together are the way round as the numbers came.

## Numbers

- **Timing, eight placements: 7 of 8 meet 83.33 MHz, 83.0 to 93.0 MHz, middle 90.1** (the
  default seed, 7: 85.3). Before this stage: 7 of 8, 82.4 to 94.2. The one that fails does so
  on the engine's old path, not on anything new.
- **+593 flip-flops, +594 LUT4, +99 carry cells, +4 multiplier blocks, +4 block RAMs**: now
  12,713 FF, 13,111 LUT4, 20 multipliers, 154 block RAMs.
- A write behind a triangle of six pixels drawn by numbers waits 452 clocks (with colours
  1,208): 25 more than behind the same triangle as a list of values at the corners. Behind
  one with nothing to draw 36, behind one left out 136.
- **Bytes on the line for a frame of the demo** (three solids, the floor; shaded, textured,
  in perspective, with levels; the model's count):

      the third solid          rows and edges   corners   with values   kept, by numbers
      20 faces                       2,306        1,838       1,346           1,303
      a ball of 80 faces             6,176        4,928       3,536           2,179
      a ball of 320 faces           19,334       15,434      10,982           6,739

  The solids with flat faces share little (a corner of the cube has another colour and
  another place in the texture on each face it is in), so for them it is no gain. A ball's
  corner is the same in five or six faces. A ball of 320 faces is 162 corners (3,564 bytes)
  and 320 triangles of three numbers and a level's word (2,560): the numbers are then the
  larger part, and strips would cut them to a third. Nothing makes strips of a mesh yet.

## What was checked

- **The rasteriser's 31 tests a fourth way**, every triangle as three kept corners and their
  numbers, against the model write for write, read for read, counter for counter.
- **A new test, all four ways** (`triangles_by_numbers`): a grid whose corners are kept
  once, as strips, as a list and as fans, in six modes; left out one way round and the
  other; numbers begun anew by `RAST_KIND` and by bit 15; nothing to draw; corners of any
  words drawn in any mode with any numbers; lists of the other three kinds in between; a
  list begun and cut short by a triangle by numbers; each mode's words of a corner; how
  long writes wait; a reset at twelve places.
- **91 deliberate faults in the wiring: 85 stopped by a test.** The other 6 change nothing
  that can be seen from outside, each for a reason that can be said (below). The faults go
  into a copy of the design, so the repository's file is never a faulty one.
- The system test draws its textured rectangle as a fan of four kept corners, through the
  serial link's bytes.
- The model's tests: 215. The demo's scene by numbers against the same sent as values: the
  same triangles and pixels; without a texture the same picture.
- Lint clean.

## What went wrong

- **Timing fell to 4 of 8 placements**, and it took three changes to get it back:
  1. The memory of corners gives a word late in the clock, and the word went straight on
     into the list's write register. Now a register in between (a clock more a triangle).
  2. The bus's write to `RAST_DRAW` was decoded and acted on in one clock, far from where
     the bus comes from. Now the word waits in a register for a clock. That is the two busy
     clocks after each number.
  3. Then all four failures were one old path: the mode's bit for perspective, from the
     register block into the engine's division, ten levels of logic. The bit had got new
     users in the register block, and one flip-flop cannot be near both. The engine now has
     its own copy, a clock late, which is safe: the engine starts two clocks after the
     write that starts it at the earliest.
  4. And then the bus's decoding into the list's write register, an old path too. What a
     word is and where it goes are now taken every clock, and only "there is a word" waits
     for the decoding.
- **Eleven faults passed at the first run of the fault list.** Five showed holes in the new
  test: nothing wrote to `RAST_KIND` while a triangle waited for its level's word; no list
  was cut short by a triangle with a level's word; no triangle with a level's word came
  after a list; no corner was half written at a reset; the leaving-out was not on at a
  reset. The test has them now.
- **Six faults cannot be seen**, so they are not counted as stopped: the three numbers in
  another order that goes round the same way (the sort puts them in order); three
  registers that reset clears and that are set again before they are read; the level's
  word taken from every number (the last one written is the level's); the word not held
  while it is looked at (nothing reads it later).
- **My test's own mistakes**: a fan that went on into the next numbers; a count of pixels
  (9, not 10); bounds for waits that I had guessed.
- **The first try at sharing in the demo sent more bytes than not sharing**: all faces of
  every solid, for the FPGA to leave out. Corners of the far side are bytes too. Now only a
  solid that really shares (fewer corners than faces) goes whole.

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
