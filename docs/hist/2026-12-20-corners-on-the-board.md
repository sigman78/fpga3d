# Edge setup in the FPGA, step 5: on the board

*2026-12-20 · the design on the board takes vertex positions · timing, bitstream,
measurements*

The last of five steps of `docs/edge-setup.md`. The board now runs a design that takes a
triangle as its three vertex positions and works the edge parameters out itself. The demo
and the board check send triangles in that format.

## The decision

The user's: "go with step 5". Mine, on the way:

- **One timing cut, then stop.** The first eight placements gave 6 of 8 at 83.33 MHz, under
  the 7 of 8 the project keeps. One path, new with step 4, and one flip-flop against it.
- **"By default" is the programs, not the class.** `raster.py demo` and `check` ask the
  design whether it has edge setup (`has_edge_setup`: does the mode register keep bit 11?)
  and send vertex positions if so; `--gradients` forces the other format. A `Raster` made by
  other code still starts with edge parameters, and `Raster.edge_setup()` turns vertex
  positions on. Many tests send lists word by word and count on that start.

## Timing

    before the cut   6 of 8 at 83.33 MHz   80.70 to 94.47 MHz
    after            8 of 8                85.67 to 94.89 MHz, middle 89.29

The slow path: `busy` holds back every register write, and step 4 had made `busy` out of the
edge setup module's own `busy`, which is "the state is not idle": a comparison of the state,
then `busy`, then "is this write taken", then the write's registers. It was the worst path
in five of eight placements. Now one flip-flop (`setting_up`) is set with the last word of
a list of vertex positions and cleared with the edge setup's `done`.

The bitstream: seed 7, 92.52 MHz. 11,159 flip-flops (13%), 16,223 logic cells (19%), 13 of
156 multiplier blocks (one more than before), 150 of 208 block RAMs.

## On the board

- `hostlink.py info` and the memory self-test: ok.
- `raster.py check`, board against model: seeds 5, 6, 7 with vertex positions, seed 5 again
  with edge parameters, and `--screen` with vertex positions: all ok.
- Triangles a second, 3,000 small ones off screen, PC's work and line and FPGA all told:

      depth only                                    5,148  ->  9,775   (+90%)
      shaded, textured, perspective, mip levels     2,215  ->  2,716   (+23%)

  The design's forecast from the bytes alone was 2,326 to 2,913 for the second line.
- The demo, 300 frames in each format: 59.5 frames a second both; the FPGA busy 1.74 ms a
  frame with edge parameters, 1.76 with vertex positions (11.8 triangles a frame); 2.19 and
  2.22 clocks a pixel. The demo is held by the display's 60 frames, not by the line.

## What was checked before the board

- `make check FRESH=1`: 146 tests and 15 proof files pass, 7 min 59 s.
- Three deliberate faults in the new flip-flop: two stopped at once, the third only after a
  test was added (below).

## What went wrong

- **6 of 8.** Above. The edge setup was "off the pixels' path", as the design said, and
  still cost timing: through `busy`.
- **A fault that no test stopped**: after a reset in the middle of a setup, the new
  flip-flop stays set and the rasteriser is busy for ever. No test reset it there. A test
  does now, at three places in a setup.
- **That new test failed on the right design first.** After any reset the texture cache
  empties itself for 64 clocks and `busy` is high: I had asked for "not busy" after three.
- **And the wrong design did not fail, it hung.** The bench waited for `busy` to end with
  no limit, so the run with the fault stood still for ten minutes until I stopped it. The
  bench's wait has a limit now.
- The demo's count of pixels a frame differs by a few from run to run (66,328 to 66,332), in
  whichever format triangles are sent: its motion goes by the clock. It says nothing about
  the two formats drawing the same pixels; the check does, and they do.

## Sharing the board

Another session (the tile renderer's, in another repository) asked for the board while the
placements ran. Agreed, at the user's word: nobody programs it or opens the serial port
without a message and an "ok, free" back; the borrower says when done; nobody writes the
flash. It had the board for about five minutes before this step's bitstream was loaded.

## What is not built

- No proof of the edge setup or its wiring.
- The `Raster` class does not send vertex positions by itself.
- The C++ player in the other repository still sends edge parameters.
- Stage 3: depth, colour and texture worked out in the FPGA from the vertex attributes.

## Angles for a write-up

- "Off the critical path" and still the critical path: how a status bit carried a state
  comparison into every register write.
- A test bench that hangs is a test that does not fail.
- 5,148 to 9,775 triangles a second from sending 13 words less.
