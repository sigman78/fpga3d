# Attribute setup in the FPGA, step 3: the module wired into the rasteriser

*2026-12-20 · simulation, and placed and routed; not on the board · `rtl/rast/rast_regs.sv`*

The third of four steps of `docs/attribute-setup.md`. The rasteriser now has mode bit 12: a
triangle's list has its three vertex positions and then each attribute's three per-vertex
values, and the hardware makes the gradients itself. With everything on that is 34 words a
triangle for 49.

## The decision

The user's: a goal for the session, "complete our 'values on fpga' goals - or rather real
tri-list submission including stage 4 to best of your knowledge". So nothing here was asked
back. Mine, on the way:

- **The attribute setup sits next to the edge setup**, in the register block, and its words
  go into the list the way the edge setup's words and the bus's go: through the same three
  registers.
- **The list is the one the model has had since step 1**: per-vertex values in the places
  where an attribute's six words begin. The count needed two more jumps (after 21, after
  30).
- **The model always has the bit now**: its `attr_setup=` option is gone, as `edge_setup=`
  went.
- **The library asks the design what it takes** (`format_of(link)`: `gradients`, `positions`
  or `vertices`) and the demo and the check send the shortest; `--format` picks
  another, `--gradients` still means the first.
- **The board waits for stage 4.** Loading it stops the picture the user is looking at and
  needs the other session's word. One loading for both stages.

## How it works

    the last word of a list, bits 11 and 12 set  -> `go` to the edge setup
    its `done`, and not `reject`                 -> `go` to the attribute setup
    its `done`                                   -> `start`, two clocks later
    the edge setup's `done` with `reject`        -> nothing, and the attribute setup does not run

The attribute setup reads its per-vertex values from the list (a 62-way choice of 16 bits,
by the place it asks for) and gets the vertex positions, the area, the direction, the first
row and the long edge's x and step from the edge setup, which keeps them until its next
`go`.

## Numbers

- A register write behind a triangle of six pixels: 427 clocks with depth only, 1,173 with
  colours (175 for a list of vertex positions). Behind a rejected list: 2 to 12.
- Two triangles of 2,944 pixels together: 4,131 clocks (3,627 from vertex positions, 3,405
  as edge parameters): 250 clocks more a triangle for the depth's setup.
- Synthesis: 12,120 flip-flops, 12,517 LUT4, 16 multiplier blocks (11,180, 10,443 and 13
  before).
- Eight seeds: 7 meet 83.33 MHz, 82.4 to 94.2 MHz, the build's seed 7 at 84.0. Before: 8 of
  8, 88.6 to 96.8. The one that misses does so in the engine (`c_34`, a colour's sum), not
  in the new logic. Of the registers the new logic feeds, the slowest among the table's are
  the word the attribute setup reads from the list (91.2 MHz at worst) and the place a word
  is written to (90.7).

## What was checked

- **The rasteriser's test in a third format** (`test_rasteriser_vertices`): all 30 tests,
  hardware against model, memory write by memory write, with every triangle sent as vertices
  with their attributes. "Any parameters" sends any words at the vertices.
- **A test for the list** in all three runs, `lists_of_vertices`.
- **The whole system** (`test_core.py`): its shaded and textured triangles go in this
  format.
- **The model's tests** and `make check`: lint (48 modules), tests, proofs pass.
- **29 deliberate faults in the wiring, all stopped in the end**: 26 by a test at once, one
  only after a test was added, one by lint when the simulator was built and, put in
  another way, by a test (below).

## What went wrong

- **"28 of 28 stopped", and nothing had run.** The script for the faults started the
  simulator from a folder where the test's module is not found. Every run failed, and a
  run that fails counts as "stopped". It is the mirror of what happened at the edge setup's
  wiring ("0 of 14 stopped": there a run that tested nothing counted as passed). The script
  now runs the design without any fault first and stops if that does not pass.
- **A fault that passed: the area with its top bit cut off.** No triangle of the
  rasteriser's tests that were run had an area of 2**31 or more (in sixteenths of a pixel,
  squared: a triangle that reaches 2,000 pixels beyond the surface on all sides). The
  module's own test has them; the wiring's had not. One is in the list's test now.
- **A speed test that knew nothing of setup**: "with colours: not a clock more". With
  the attribute setup it is 249 clocks more a colour, and the test now says so.
- **One more fault stopped by lint, not by a test**: the simulator was not built. Put in
  again in a way that lint accepts, a test stops it.

## What is not built

- **Not on the board.** No bitstream loaded; triangles a second not measured.
- **No proof** of the wiring, as before.
- The from-scratch check (`make check FRESH=1`) has not been run on this branch.

## Angles for a write-up

- The same mistake from the other side: "all stopped" because nothing ran.
- Margin spent: from 8 of 8 seeds to 7 of 8 without touching the path that misses.
