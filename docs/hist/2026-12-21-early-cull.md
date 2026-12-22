# A culled triangle leaves as soon as its winding is known

*2026-12-21, on `main`. Back-face culling used to wait for the whole of edge setup before it
dropped a triangle. Edge setup now ends such a triangle itself, ten clocks in. On the board a
culled triangle costs the FPGA 39 clocks with depth only, where it was about 180.*

## How it came about

While the specification's line on culling was written (`2026-12-21-specification-checklist.md`),
the code said something the writer had told the user wrongly a message earlier: the winding of
a triangle is known ten clocks into edge setup, but `rast_regs` looked at it only at edge
setup's `done`, about 150 clocks later. Three edges were divided out for a triangle nobody
wanted. That was offered to the user as a small change by itself. The user: "go ahead
implement".

## What was built

Edge setup works in four jobs. The first is the direction's sum, the triangle's area with
its sign, from two products: its sign is word 0 of the list (`left`), and a sum of 0 already
ended the triangle there as degenerate. The winding of the triangle in the order its indices
came is that sign, turned over if primitive assembly's sort swapped an odd number of
vertices, and again for a strip's every second triangle.

- `rast_edge_setup.sv` has two more inputs, taken at `go` like the vertices: `cull`, and
  `cull_left`, the `left` that is not wanted. In the state that looks at the sum (`S_AREA`),
  a triangle with that `left` goes the way of a degenerate one: `reject`, no word written,
  `done` in the next clock. `area_known` stays low for it, so attribute setup's reciprocal
  does not start.
- `rast_regs.sv` gives it `cull = indexed && RAST_PRIM[2]` and
  `cull_left = RAST_PRIM[3] ^ swapped ^ odd`, and no longer has a `culled` of its own: a
  culled triangle is a rejected one to it.
- The model (`raster_model.py`) culls before it puts words 0 to 18 into the list, as the
  hardware now does. Nothing that can be read changed: no register shows those words, and
  the next triangle brings its own.

Nothing changes in what is drawn, in any register or for the PC.

## Checks

- `test_rast_edge_setup.py`: a new test, 3,000 random triangles with culling on or off and
  either direction unwanted: culled ones end with `reject`, no word written, within 12
  clocks of `go`; the others get every word as the model has it. The inputs are scrambled
  after `go`, as the vertices are.
- `test_rasteriser.py`, the test that times a write behind an indexed triangle: behind a
  culled one it now waits 37 clocks, exactly as behind a degenerate one (it was about 150).
  The writer's first version of that line asserted that culled waits longer than rejected,
  and failed: that test's rejected triangle is three vertices on a line, which is found in
  the same state.
- `make check` passes: 278 tests, the video simulation, 15 proof files.
- Seeds: 15 of 16 meet 83.33 MHz, 75.49 to 92.25 MHz, middle 90.59 (before: 15 of 16,
  middle 91.66). Nothing of edge setup is among the slow registers. The one that fails
  (seed 16) does so from the UART FIFO's block RAM to the bridge, the path that the RAM
  placement hook's four free sites a row are there for: in this placement the FIFO's RAM
  still landed far.
- On the board (SRAM load, bitstream seed 7, 91.37 MHz): the check against the model passes
  in the four formats, 20 rounds each. Measured with a grid of 450 triangles drawn twelve
  times as an indexed list:

| | FPGA busy, clocks a triangle sent | |
| --- | --- | --- |
| | all drawn | all culled |
| depth only | 284 | 39 |
| shading, texture, perspective, mip levels | 404 | 98 |

  The demo, whose round solids are culled by the FPGA: 2.67 ms busy a frame where it was
  2.80.

## What it says

- 98 clocks for a culled triangle with everything on is primitive assembly: it makes S, T
  and Q of the three vertices before edge setup ever starts. The cull would have to come
  before that to reach the "about 10 clocks" of `goal-10k-tris.md`; that is the rework of
  assembly planned there.
- On the serial line none of this shows in triangles a second: the line is the limit (the
  FPGA was busy 18 % of the time at most). It counts once the link is fast.

## Angles

- The before-figure of "about 180" on the board was not measured; it is 39 plus the 140
  clocks of edge setup that are no longer run (111 to 150 by the triangle).
- The UART FIFO's RAM could be given a site by the placement hook as well; one seed in
  sixteen says so.
