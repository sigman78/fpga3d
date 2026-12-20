# Edges in the FPGA, step 4: the set-up wired into the rasteriser

*2026-12-20 · simulation only, not on the board · `rtl/rast/rast_regs.sv`*

The fourth of five steps of `docs/edges-in-fpga.md`. The rasteriser now has mode bit 11: a
triangle's list begins with six words, its three corners, and the hardware makes the nineteen
words of rows and edges itself before it draws. 13 words less a triangle on the line.

## The decision

The user's: "go". The design document had the wiring. Mine, on the way:

- **The set-up sits in the register block**, next to the list it reads and writes. The
  engine is not touched: it gets `start` and a list, as before.
- **The set-up's words go the way a word from the bus goes**: through the same three
  registers (word, place, "write it") into the list. No second way into 992 flip-flops.
- **The corners are still kept twice** (in places 0 to 5 of the list, and in the set-up
  module: 96 flip-flops). Step 3 hoped to save them. It cannot be done simply: the set-up's
  own words 0 to 5 go to the very places the corners are in, while it still needs them.
- **The model always has the bit now**, as the hardware does: its `corners=` option is gone.

## How it works

    the last word of a list, mode bit 11 set    -> `go` to the set-up (not `start`)
    the set-up: reads places 0 to 5 and the surface's height, writes words 0 to 18
    its `done`, and not `none`                  -> `start`, two clocks later
    its `done` with `none`                      -> nothing: no drawing, no triangle counted

After word 5 the count goes on at word 19. `busy` covers the set-up from the clock after the
last word, so every register write behind the list waits, as it does behind a drawing. The
counter of busy clocks counts the set-up's clocks too.

## Numbers (simulation)

- Two triangles of 2,944 pixels together: 3,405 clocks sent as rows and edges, 3,627 sent as
  corners. 111 clocks more for each (each has a flat side, so one short edge has no rows).
- A register write behind a triangle of six pixels sent as corners waits 175 clocks; behind a
  list with nothing to draw, 2 to 12.

## What was checked

- **The rasteriser's test** (`sim/cocotb/test_rasteriser.py`, hardware against model, memory
  write by memory write): all 29 tests a second time with every triangle sent as corners
  (`test_rasteriser_corners`), among them "any parameters", which then sends any six words
  as corners. A new test in both runs, `lists_from_corners`: shapes of every kind, six lists
  with nothing to draw, the height taken when the list is complete, the bit turned on and
  off within a list, lists of both kinds after each other, and how long a write waits.
- **The whole system** (`test_core.py`, through the serial line): most triangles of its
  drawing test sent as corners; memory and screen as the model has them. 9 of 9.
- **The model's tests**: 105 pass.
- **15 deliberate faults in the wiring**: 14 stopped. The fifteenth is not a fault: the
  drawing started as soon as the set-up's last word is written. That word is in the list a
  clock before `start` either way. Started one clock earlier still, it is stopped.
- `make check`: lint clean, tests and 15 proof files pass.

## What went wrong

- **"0 of 14 faults stopped", every one "passes".** My script for the faults ran the
  simulator without the path to the test's module. The simulator said "no module named
  test_rasteriser", ran no test, and ended with exit code 0. A run that tests nothing looks
  like a run in which nothing fails. The script now wants to see the line that says how many
  tests ran, and says "did not run" otherwise.
- **Three wrong numbers of my own in the new test**: pixels counted by hand (3 for 1, 10
  for 6). The hardware and the model agreed with each other each time.
- **A test idea that could not work**: "turn the bit off within a list, and the triangle
  before is drawn again from the set-up's words". It is not: places 0 to 5 hold the corners
  while a list comes in, so the set-up's words 0 to 5 are gone by then. The test now puts
  those six back (the model's) and so checks the set-up's words 6 to 18 in the list.

## What is not built

- **Not placed and routed.** No timing, no bitstream; the board runs the design of before.
  Step 5, with the library sending corners by default once the board has shown it.
- **No proof** of the set-up or its wiring (see step 3's entry).
- The from-scratch check (`make check FRESH=1`) has not been run on this branch.

## Angles for a write-up

- A fault script that tested nothing, and how "0 of 14" gave it away.
- A deliberate fault that turned out to be a correct design.
- Why the corners are kept twice: the output goes where the input is.
