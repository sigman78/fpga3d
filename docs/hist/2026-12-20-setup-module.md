# Edge setup in the FPGA, step 3: the edge setup module

*2026-12-20 · a new module, not wired in yet · `rtl/rast/rast_edge_setup.sv`*

The third of five steps of `docs/edge-setup.md`. Six words go in (a triangle's three vertex
positions, x and y in sixteenths of a pixel), 19 come out: direction, top row, the rows of
the two parts, and five words for each of the three edges. They are the words the reference
model's `edge_setup_words` has, one for one.

## The decision

The user's: "merge it, push and go with step 3 - setup module" (and, about the from-scratch
check before the merge of step 2: "skip and merge it"). The design document had the sums.
Mine, on the way:

- **One of everything.** One multiplier, one divider, one sum, used one after another. A
  triangle's setup is done long before its last byte could be followed by another
  triangle's first: a word on the line takes 555 clocks.
- **Four jobs of the same shape.** The direction's sum and each edge's p are all "two
  products, added up". So there is one piece of sequence for it (MUL1, MUL2, ADD1, ADD2),
  and what differs between the jobs is which numbers go in.
- **No proof of its own in this step.** See "What is not built".

## How it works

    rows      top, bottom (each held to the surface), middle; vertices in order? any rows?
    job 0     (b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y): its sign is the
              direction, 0 is a degenerate triangle. Then words 0 to 3.
    job 1..3  the edge a-c, a-b, b-c:
                  p = (P.x - 8) * dy + dx * (16 * row + 8 - P.y) + 16 * dy - 1
                  x, e    = (p >> 4) divided by dy        17 clocks
                  step, n = dx divided by dy              17 clocks
                  d       = dy
              or five words of 0 for an edge that has no rows.
    done

The multiplier's two numbers are set in one clock, the product is there two clocks later;
the two multiplications of a job follow each other, so a job's sum is ready after four.

The numbers divided can be negative and the quotient must be rounded down. dy * 65536 is
added first: the dividend is positive then, and the quotient is 65536 too large, which the
16 bits that are kept do not show. That is why the divider has 17 bits of quotient.

A word is written with `wr`, its place and its value; `done` comes a clock after the last
word, and `reject` with it says nothing was written.

## Numbers

- **Clocks**, from `go` to `done`: 148 for a triangle with two short edges, 109 if one of
  them has no rows (a flat top or bottom, or the bend outside the surface), 4 to 9 if the
  triangle is rejected. The design's estimate was "about 150".
- **Size**, synthesised alone: 436 flip-flops, 631 lookup tables, one multiplier block. The
  estimate was "about 300 flip-flops". What it left out: the multiplier's own registers
  (two numbers in, a product out: 72), the sum (36), and the rows and an edge's ends kept
  apart from the vertex positions.

## What was checked

- **Simulation** (`sim/cocotb/test_rast_edge_setup.py`, top `sim/cocotb/tb_edge_setup.sv`):
  6,000 triangles against the model, word for word: 2,619 with words, 3,381 rejected (then
  no word written). Around a surface, over the whole range of 16 bits, flat, thin, on one
  line, between two rows, any six words at all; heights 0 to 1024. The inputs change while
  it works; three in ten are started in the clock the one before is done. 14 examples by
  hand, the steepest step either way among them. A reset at 22 places in a setup.
- **The divider's two rules** are checked by the simulation in every division (`promise`):
  no start while it works, and a quotient that fits. Neither was broken.
- **31 deliberate faults** in the module, one at a time: 31 stopped by the test.
- **The quotients' range**, in Python, 651,387 edges with rows over the whole range of the
  vertex positions: x from -2048 to 2048. The divider takes -65536 to 65535.
- `make check`: lint clean (47 modules), tests and 15 proof files pass.

## What went wrong

- **A sign lost in a width cast.** `33'(sum[35:4])`: a part of a signed number, picked out
  with a range, is not signed any more, and the cast filled the top with 0. Seen on reading
  the line again, before the first run; written as `{sum[35], sum[35:4]}` now. The fault
  "p's sign lost" puts it back, and the test stops it.
- **The bench's own counter**: with one triangle started in the clock of the `done` before,
  "done: stop counting" came after "go: start counting" and won. Order exchanged.
- The test passed at its first run. That is why the 31 faults were run before anything was
  believed.

## What is not built

- **Nothing uses the module.** The design on the board is as it was. Step 4 wires it into
  the register block: the list of 12 words, the mode bit, the engine started when the
  edge setup is done, and the rasteriser's and the system's tests with vertex positions.
- **No proof.** That the words are right is a statement about products and quotients, which
  a solver does not get through at these sizes (the divider's own proof needed a way round
  for that). What a proof could say cheaply is about the sequence (never two starts of the
  divider, a `done` for every `go`), and for that the divider's rules, which are
  assumptions inside a proof, would have to be turned into things to prove when the
  divider sits inside another module. The project has no way of doing that yet. The
  simulation checks those rules instead.
- **That a quotient always fits 17 bits is argued, not proved**: x lies between the edge's
  two ends, which are within 2048 pixels of 0. Measured range above.
- **Timing.** The module has not been placed and routed. Step 5.
- The 96 flip-flops that keep the vertex positions may not be needed once the module reads
  the list the register block already keeps. To be seen in step 4.

## Angles for a write-up

- Four sums of one shape: one multiplier and a table of what goes in.
- Dividing a negative number with an unsigned divider by adding the divisor times 65536.
- A test that passes the first time, and the 31 faults that say it could have failed.
- `33'(x[35:4])`: where SystemVerilog forgets a sign.
- Estimates against what was built: 150 and 148 clocks, 300 and 436 flip-flops.
