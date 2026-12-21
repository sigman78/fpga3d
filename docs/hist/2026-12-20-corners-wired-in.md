# Edge setup in the FPGA, step 4: the module wired into the rasteriser

*2026-12-20 · simulation only, not on the board · `rtl/rast/rast_regs.sv`*

The fourth of five steps of `docs/edge-setup.md`. The rasteriser now has mode bit 11: a
triangle's list begins with six words, its three vertex positions, and the hardware makes the
nineteen words of edge parameters itself before it draws. 13 words less a triangle on the
line.

## The decision

The user's: "go". The design document had the wiring. Mine, on the way:

- **The edge setup sits in the register block**, next to the list it reads and writes. The
  engine is not touched: it gets `start` and a list, as before.
- **The edge setup's words go the way a word from the bus goes**: through the same three
  registers (word, place, "write it") into the list. No second way into 992 flip-flops.
- **The vertex positions are still kept twice** (in places 0 to 5 of the list, and in the
  edge setup module: 96 flip-flops). Step 3 hoped to save them. It cannot be done simply: the
  edge setup's own words 0 to 5 go to the very places the vertex positions are in, while it
  still needs them.
- **The model always has the bit now**, as the hardware does: its `edge_setup=` option is
  gone.

## How it works

    the last word of a list, mode bit 11 set    -> `go` to the edge setup (not `start`)
    the edge setup: reads places 0 to 5 and the surface's height, writes words 0 to 18
    its `done`, and not `reject`                -> `start`, two clocks later
    its `done` with `reject`                    -> nothing: no drawing, no triangle counted

After word 5 the count goes on at word 19. `busy` covers the edge setup from the clock after
the last word, so every register write behind the list waits, as it does behind a drawing.
The counter of busy clocks counts the edge setup's clocks too.

## Numbers (simulation)

- Two triangles of 2,944 pixels together: 3,405 clocks sent as edge parameters, 3,627 sent as
  vertex positions. 111 clocks more for each (each has a flat side, so one short edge has no
  rows).
- A register write behind a triangle of six pixels sent as vertex positions waits 175 clocks;
  behind a rejected list, 2 to 12.

## What was checked

- **The rasteriser's test** (`sim/cocotb/test_rasteriser.py`, hardware against model, memory
  write by memory write): all 29 tests a second time with every triangle sent as vertex
  positions (`test_rasteriser_positions`), among them "any parameters", which then sends any
  six words as vertex positions. A new test in both runs, `lists_of_positions`: shapes of
  every kind, six rejected lists, the height taken when the list is complete, the bit turned
  on and off within a list, lists of both formats after each other, and how long a write
  waits.
- **The whole system** (`test_core.py`, through the serial line): most triangles of its
  drawing test sent as vertex positions; memory and screen as the model has them. 9 of 9.
- **The model's tests**: 105 pass.
- **15 deliberate faults in the wiring**: 14 stopped. The fifteenth is not a fault: the
  drawing started as soon as the edge setup's last word is written. That word is in the list
  a clock before `start` either way. Started one clock earlier still, it is stopped.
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
  before is drawn again from the edge setup's words". It is not: places 0 to 5 hold the
  vertex positions while a list comes in, so the edge setup's words 0 to 5 are gone by then.
  The test now puts those six back (the model's) and so checks the edge setup's words 6 to 18
  in the list.

## What is not built

- **Not placed and routed.** No timing, no bitstream; the board runs the design of before.
  Step 5, with the library sending vertex positions by default once the board has shown it.
- **No proof** of the edge setup or its wiring (see step 3's entry).
- The from-scratch check (`make check FRESH=1`) has not been run on this branch.

## Angles for a write-up

- A fault script that tested nothing, and how "0 of 14" gave it away.
- A deliberate fault that turned out to be a correct design.
- Why the vertex positions are kept twice: the output goes where the input is.
