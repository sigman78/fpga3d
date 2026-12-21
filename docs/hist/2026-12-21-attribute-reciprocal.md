# Attribute setup with a reciprocal: 1,048 clocks to 64

*2026-12-21, branch `attr-recip`. Designed, agreed, built in four steps, checked in simulation
and by proof, placed and routed, and on the board. The words that setup makes are no longer
the exact ones: a quotient can be 1 nearer to 0. Timing came out at 6 of 8 seeds, one short of
the project's rule.*

## How it came about

In the morning the bounded division (`2026-12-21-bounded-division.md`) took setup of an
indexed triangle from 2,014 clocks to about 1,300. The user had expected more: "i have
expected larger drops not 2014 -> 1300 which is good but at least x4 less than i expect? What
can we do next?"

The answer was an account of where the 1,300 were: 870 still division (halved, not removed),
and 430 that no divider touches, because every stage does one thing at a time. So a fourfold
drop was about the floor of that structure, and going under it meant changing the structure.
Five steps were listed; the one that gets past the floor was the reciprocal with the
multiplier used every clock. The user: "go with the reciprocal, write the design first".

## The design, and what was asked before building

The design (`docs/attribute-reciprocal.md`) fixed three things:

- **The arithmetic.** The area moved left until its top bit is set; a reciprocal of 34 bits of
  that; the whole dividend times it; moved right and rounded. 34 bits and not 32 because a
  multiplier block takes 17 bits of it at a time either way.
- **Where the reciprocal's time comes from.** Edge setup knows the area in its 8th clock and
  works on for at least 100 more. The reciprocal is made in that time and costs nothing.
- **A pipeline, not a faster state machine.** An attribute enters every six clocks: six words
  to read at most, six products with the reciprocal's two halves, six words to write.

Before the design was written, its exact arithmetic went into the study and was measured:
each quotient within 1 of the exact one on 1.2 million values, 25 pixels of 37 million with
another depth by one step, nine drawn scenes unchanged. Three decisions were left to the user
(pipeline or one multiplier; the rule's new wording; whether the divider keeps its short
start), each with a recommendation. The user: "agreed on all of that, lets do it on a branch".

## What was built, in four steps

1. **The model**: the new arithmetic beside the old, with a test that each quotient below
   2**32 is the exact one or the whole number next to it towards 0.
2. **The hardware, beside the old**: `rast_attr_recip` (the reciprocal) and `rast_attr_setup`
   written anew, tested against the model. The old module stayed in the rasteriser for this
   step under another name, so that every commit passed every test.
3. **Into the rasteriser**: the register block takes the pipeline, the model switches over,
   the old module goes.
4. **Seeds, bitstream, board, documents.**

The pipeline's registers each take what they take in a fixed clock of the six, whether there
is a valid attribute or not. Only the reading and the writing know which attributes there
are. That keeps the control to two small counters and no enable on any wide register.

## Numbers

| | Yesterday | This morning | Now |
| --- | --- | --- | --- |
| Attribute setup, depth only | 250 clocks | 148 | 28 |
| Attribute setup, all seven attributes | 1,762 | 1,048 | 64 |
| Setup of an indexed triangle, everything on | about 2,014 | about 1,300 | about 320 |
| FPGA busy for such a triangle on the board, pixels included | about 2,100 | about 1,390 | about 440 |
| Multiplier blocks in the design | 24 | 24 | 32 |
| Flip-flops | 13,687 | 13,687 | 14,579 |
| Seeds meeting 83.33 MHz | 8 of 8 | 7 of 8 | 6 of 8 |

On the board every way of sending is now held back by the serial line, strips included:
17,202 triangles a second with everything on (16,623 this morning), the FPGA busy 9 % of the
time (28 %). The demo: 2.80 ms busy a frame (3.47, and 3.96 yesterday).

## Checked

The model's arithmetic on 41,589 values. The reciprocal alone on 3,102 areas. The pipeline
against the model, word for word, on 20,000 triangles, 847 of them with the reciprocal made
late on purpose, and a reset at every clock. The divider's proof at the new size. The whole
check: 278 tests in the four formats, the video simulation, 15 proof files. The board's check
against the model in the four formats.

## What went wrong

- **The start value was written over.** It waits in a small memory for its quotient, 22
  clocks. The memory's write happens in a fixed clock of the six like everything else, and
  after the last attribute had been read, the next six clocks wrote the last word read into
  the last attribute's place. Every other register may take what a clock without an attribute
  brings; this one may not. Found by the first run of the test: three words wrong in 62.
- **The test's expected wait was off by one**, twice, in both directions, before the
  reciprocal's clocks were counted properly (38 to 69).
- **Timing: 6 of 8 seeds.** Both failing paths are old ones outside attribute setup
  (primitive assembly's multiplier, the pixel engine's alpha product); the new module's
  slowest path allows 90.6 MHz. The mean moved from 84.80 to 84.51 MHz, the middle seed from
  85.28 to 84.77. It was not chased in this step, and it is the first thing to settle before
  this branch goes to main.
- **A test that says more than is true now.** 600 triangles drawn in all four formats still
  give the same picture, and the test still asserts it. Between the formats where the PC
  divides and those where the FPGA multiplies that is no longer certain: about one pixel in a
  million can differ by a depth step. The test's comment says so.

## Angles for a write-up

- The first speed-up (half the division) kept every word and felt safe. The second gave up
  exactness of a quotient's last bit and bought sixteen times. What made the second one
  acceptable was measured beforehand, in pixels.
- "Where does the reciprocal's time come from" had an answer already in the design: the
  stage before knows the number early and is slow.
- Six clocks an attribute was not a target. Reading, multiplying and writing each came to six
  by themselves.
- After this, attribute setup is the small part of setup. The two stages that were never
  looked at, because they were a fifth of the total, are now four fifths of it.
