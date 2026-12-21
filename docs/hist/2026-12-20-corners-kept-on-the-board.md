# Corners kept in the FPGA, step 4: on the board, with stage 3

*2026-12-20 · measured on the ULX3S 85F · bitstream of seed 7, 85.3 MHz*

The last step of `docs/corners-kept.md`, and the board part of `docs/values-in-fpga.md`
that had waited for it: one bitstream with both. The board takes a triangle four ways now:
rows and edges, corners, corners with their values, and numbers of corners that it keeps.

## The decision

Under the user's goal for the session ("real tri-list submission including stage 4 to best
of your knowledge"), so the choices are mine:

- **One loading of the board for both stages.** The board is shared with another project's
  session, which was asked first and said "ok, free"; loaded into the FPGA's SRAM, not
  the flash; told "done, free" afterwards.
- **The board's check draws shared meshes too** when it sends by numbers: 3 to 12 kept
  corners with any of colours, texture and distances, and a list, a strip or a fan of any
  of their numbers, some with one way round left out. Before, the check by numbers was
  three corners of its own for every triangle, which shares nothing.

## Numbers (all measured on the board)

**The check against the model**: all four ways, 5 rounds each and the drawn textures: every
pixel the model's. By numbers with shared meshes: 12 rounds, 2,019 triangles, the same. The
link's test and the memory's self-test (2 passes of 16 M words): ok.

**Triangles a second**: a grid of 16 by 16 corners, 450 triangles of about 7 pixels a side,
off screen, twelve times over (`scripts/bench_grid.py`):

    what is on                      corners with values   by numbers, a list   by numbers, strips
    depth only                         12,361  (23.0)        28,128  (9.5)        49,555  (5.8)
    colours                             8,135  (35.0)        23,585  (11.7)       27,985  (8.0)
    colours, texture                    4,784  (59.1)        17,262  (16.3)       17,256  (12.6)
    and perspective, levels             3,858  (73.1)        13,208  (20.6)       14,481  (16.9)

In brackets: bytes a triangle on the line. With everything on that is 3.8 times as many
triangles a second as stage 3 gives, and with depth only 4 times. (Stage 2, corners with
the PC's steps, measured 2,215 to 2,716 with everything on.)

What is slow now (triangles a second times bytes a triangle): as corners with values the
line is full in every row, 282,000 to 285,000 of its 300,000 bytes a second. As a list of
numbers it is all but full again, 267,000 to 281,000: fewer bytes, as many more triangles.
As strips it is full with depth only (287,000) and not with colours or a texture (217,000
to 245,000), and there the FPGA is not full either (busy 37 to 45 % of the time), nor the
PC: the library alone, with no board, makes eight times as many triangles a second and
more. What is left is the link, which stops and waits for a reply every 4,096 bytes so as
not to overrun the FPGA's buffer. That is my reading of the numbers (they repeat to within
a few triangles a second from run to run); it was not measured by itself.

**The demo** (three solids, the floor, the band; everything on), 600 frames each:

    the third solid        triangles    bytes a frame           frames a second
                           a frame      values    by numbers    values    by numbers
    20 faces                  20.6       1,602       1,229       59.5        59.5
    a ball of 80 faces        48.6       3,624       2,413       59.5        59.5
    a ball of 320 faces      158        11,583       6,967       19.8        29.8

A frame every sixtieth is 4,900 bytes at most. The ball of 320 faces is a frame every
third sixtieth as values and every second by numbers.

## What went wrong

- **I wrote "what is slow is the PC's Python" into three documents before I had timed
  it.** Timed alone, the library is eight times faster than the board's rate at the least.
  The documents say what the numbers say now.
- **`demo --ball` did not start**: the demo's argument was named `ball`, and hid the
  function `ball()` that makes the solid. No test runs the demo itself (the model's test
  runs what the demo draws with, not the demo); the board found it at once. Renamed.
- Nothing else: the four ways' checks and the shared meshes were right at the first run on
  the board.

## What is not built

- Strips are not found in a mesh: the demo's ball goes as a list of numbers. Its 320
  triangles are 2,560 bytes of numbers and levels' words a frame, and strips would be about
  a third of that.
- The level's word is still the PC's, one for each triangle, and with texture it is now a
  large part of a triangle's bytes (2 of 6.9 in a strip).
- No more than 256 kept corners; no clipping; no transform or lighting in the FPGA.

## Angles for a write-up

- From 73 bytes a triangle to 17 without changing what a triangle is.
- When the line stops being what is slow, what is? Not Python, as I first wrote down.
- A shared board and two sessions: "ok, free" and "done, free".
