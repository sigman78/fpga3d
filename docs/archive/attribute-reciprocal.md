# Attribute setup with a reciprocal: design

*Note of 2026-12-30: with version 3 of the registers every triangle comes from the vertex buffer, and `RAST_PARAM`, `RAST_MODE` bit 11 and the formats `pc_setup` and `unindexed` are gone (`draw-calls.md`, step 2). The arithmetic is as described here; `sim/models/recip_study.py` was deleted the same day, since it runs only with the library of commit `7cab9b1`, where it can still be found.*

*2026-12-21. A design, written before any model or hardware ("go with the reciprocal, write the
design first"). Three things in it were the user's to decide; each had a recommendation, and
the user took all three the same day ("agreed on all of that, lets do it on a branch").*

*Built the same day, on branch `attr-recip`: the model, the two modules, their wiring into the
rasteriser, and on the board. What was measured, and where the build differs from the text, is
in "As built" at the end; the clock counts and sizes in the text itself are the design's
estimates, left as they were written. The arithmetic's numbers were measured before the design
was written (`sim/models/recip_study.py`, way `design`).*

## Why

Setup of an indexed triangle with everything on is about 1,300 clocks, 1,048 of them
attribute setup (`attribute-setup.md`). Of those, 756 are 21 divisions by the same number,
the triangle's area, and the other 292 are one multiplier and one word of the list used one
step at a time. The bounded division of this morning halved the divisions; it cannot remove
them. Dividing once and multiplying 21 times can, and a pipeline of multipliers takes the
one-step-at-a-time away with it.

What it costs was studied first (`hist/2026-12-21-reciprocal-study.md`): from 32 bits of
reciprocal on, no picture changes; what is left is one depth step at a rare pixel. The user:
"lets say im okay with dropping down to 32 bit".

## The arithmetic

As now, for an attribute with the values va, vb, vc at the vertices a, b, c (top to bottom):

    across = (vb - va) * (c.y - a.y) - (vc - va) * (b.y - a.y)
    down   = (vc - va) * (b.x - a.x) - (vb - va) * (c.x - a.x)
    along  = across * dx + down * dy          the way from a to the first pixel's centre

(across and down with the other sign where the direction's sum was below 0, as now.) What
changes is how the three are divided by the area:

    n       = how far the area is moved left for its bit 31 to be set (0 to 31)
    inverse = (2**65 - 1) // (area << n)      34 bits, the top one set
    q(d)    = ((d * inverse >> (64 - n)) + 1) >> 1

    per pixel = q(16 * across)
    per row   = q(16 * down) + step * per pixel
    start     = va + q(along)                 and half a unit more for depth and colour

q(d) is d / area rounded to the nearest, with the inverse in place of the division: the
product moved right one place less than it should be, one added, and the last place dropped.
Half the area is no longer added to the dividend. Each result is kept as its low 32 bits, as
now. Whole numbers only; `>>` keeps the sign.

2**65 - 1 and not 2**65, so that the inverse fits 34 bits when the area is a power of two;
for any other area the two give the same.

**34 bits and not 32** because the multiplier takes the inverse in two halves of 17 bits
either way (a multiplier block is 18 by 18 with a sign), so 34 cost what 32 would.

**Measured** for exactly this arithmetic, against the words of the design as built:

| | |
| --- | --- |
| Each of the three quotients against the exact one, 698,284 values of 100,000 triangles around the screen | differs for 0.04 to 0.08 % of them, by 1 |
| The same, 508,820 values of 100,000 extreme triangles | differs for 0.2 to 0.5 %, by 1 |
| Every pixel of 3,945 triangles, 37 million | 25 pixels with another depth, by one step of 65,536: one in 1.5 million. No colour part, no texture coordinate |
| Nine scenes drawn on the model, two of them made hard for depth, 691,200 pixels | none differs |

A triangle thinner than a pixel, whose quotients do not fit 32 bits: its words wrap around
now and will then, to other numbers. Nothing was promised for those, and the model will say
what they are by doing this same arithmetic.

## The hardware

![Attribute setup with a reciprocal](../diagrams/attr-recip.svg)

**The reciprocal, once a triangle.** Edge setup knows the area in its eighth clock and then
works on the edges for at least 100 clocks more (an edge with rows is 45 clocks, and a
triangle that is not rejected has two at least). In that time: the area is moved left a place
a clock until bit 31 is set, 31 clocks at most, and then `div_serial` with 34 quotient bits
divides 2**65 - 1 by it, 35 clocks. So the inverse costs no clock of its own. Attribute setup
waits for "the inverse is ready", not for a number of clocks.

**The attributes, in a pipeline.** Today one attribute is worked out from start to end before
the next begins. In the pipeline an attribute enters every six clocks and the seven follow
each other through the same stages:

| Stage | What | With |
| --- | --- | --- |
| Fetch | the attribute's 3 or 6 per-vertex words, one a clock: va, vb - va, vc - va | the list's read port |
| Across, down | four products, two differences | multiplier 1: 33 by 18 bits, 2 blocks |
| Along | two products, one sum | multiplier 3: 50 by 18 bits, 3 blocks |
| Times the inverse | 16 across, 16 down, along, each times the inverse's lower and upper 17 bits: six products, three sums of 102 bits | multiplier 2: 68 by 18 bits, 4 blocks |
| Shift and round | each sum moved right by 64 - n (one of 32 places), 1 added, the last bit dropped | a shifter of 35 bits |
| The step | "per pixel" times the long edge's step | multiplier 4: 32 by 18 bits, 2 blocks |
| Results | the three sums above; 6 words written, one a clock | the list's write port |

Six clocks is not chosen: it is what three things come to by themselves. An attribute has at
most 6 words to read, its three quotients are 6 products on multiplier 2, and it has 6 words
to write, each one a clock.

Reading ahead is safe: no attribute's six result words are another attribute's per-vertex
words that are still to be read (red's go where the colours were, and red is the last of the
colours to be read, as now).

No operand of a multiplier comes through a wide multiplexer: each multiplier has its few
sources (multiplier 2: three dividends and the inverse's two halves). The sum of 102 bits and
the shifter are each a clock of their own.

**Clocks, estimated:** about 30 from `go` to the last word with depth only, about 70 with all
seven attributes (30 and six for each attribute more), against 148 and 1,048. Setup of an
indexed triangle with everything on: about 320, against 1,300, and then primitive assembly
(103) and edge setup (149) are the larger part.

**Size, estimated:** 11 multiplier blocks where there are 3 (the design: 32 of 156); 1,500 to
2,000 flip-flops where there are 804; about as many LUTs as now. The divider is 34 by 32 bits
where it was 68 by 32.

**What goes away:** the divisions in attribute setup, and with them the short start of the
divider (`SKIP`) that was built this morning. `div_serial` keeps it, proved and tested, with
no user in the design.

## What it changes outside the module

- **The rule for precision.** It was "an interpolant's words within 1 in the last bit of the
  exact ones". The quotients keep that. The per-row word is a quotient plus the step times
  "per pixel", so it can be off by 1 and the step: that follows from "per pixel" being off by
  1, and is not a second error. The new wording is one of the decisions below.
- **The model** (`attr_setup_words`) does this arithmetic, and the hardware is checked against
  it word for word, as now. Its own test, which compares with exact arithmetic, becomes "each
  quotient within 1".
- **The submission formats.** `pc_setup` (obsolete; `gradients` when this was written) is the PC's
  words, exactly rounded. `unindexed` (then `vertices`) and `indexed` are the FPGA's. The same triangle sent in two formats can
  then differ by a depth step at one pixel in a million or so. Every check compares the board
  with the model in the same format, so the checks stay pixel for pixel.
- **Edge setup** says when the area is known (one more output).

## Not in this design

- Edge setup and primitive assembly: 149 and 103 clocks, the next two steps, both exact.
- Setup of the next triangle while this one is drawn.
- The reciprocal faster than 66 clocks (it need not be, until edge setup is under that).
- The triangle LOD, still the PC's.

## Another way, looked at

**One multiplier, used every clock**, the attributes one after another: the present module
with a longer program. About 24 clocks an attribute, 180 for seven; 4 multiplier blocks
where there are 3. It is the smaller change. It needs wide multiplexers in front of the one
multiplier (eight sources of 68 bits), and it stops at 180: the pipeline's 70 cannot be
grown out of it.

## How it will be checked

- The arithmetic: done (above), and the model's test will assert "each quotient within 1" on
  random triangles of every kind.
- The module against the model, word for word: the 20,000 triangles of today's test, with
  attributes of every kind, rejected triangles, a reset at any clock, one triangle started in
  the clock the one before is done. New: the list's words read ahead while results are
  written.
- The divider's proof at 34 by 32 bits.
- The rasteriser's tests in the four formats, the whole check, eight seeds (the rule: 7 of 8
  at 83.33 MHz; if a wide sum costs that, it gets a register and a clock).
- On the board: the check in the four formats, the grid, the demo, before and after.

## The order of work

1. The model: the new arithmetic beside the old, and its test. Nothing else changes yet.
2. The module, rewritten, with its test against the new arithmetic. Not wired in.
3. Wired in: edge setup's new output, the model switched over, the rasteriser's tests.
4. Seeds, the bitstream, the board. Documents, diagrams, the explainer page.

Each step is committed and measured before the next.

## Decided

(User, 2026-12-21: all three as recommended.)

1. **The pipeline or the one multiplier.** Recommended: the pipeline. It is the larger piece
   of work (four multipliers, a module written anew) and gives about 70 clocks; the other
   gives about 180 and is nearer to what is there.
2. **The rule's new wording.** Recommended: "each of an attribute's three quotients is
   within 1 in its last bit of the exact quotient; nothing is promised for a triangle thinner
   than a pixel". Measured: holds for 1.2 million values.
3. **The divider's short start.** Recommended: keep it in `div_serial`. It is proved and
   costs nothing where it is not used; taking it out again is more change than leaving it.

## As built *(2026-12-21, branch `attr-recip`)*

**What there is.** `rtl/rast/rast_attr_recip.sv`, the reciprocal; `rtl/rast/rast_attr_setup.sv`,
written anew as the pipeline (its header has the clock of every register); one more output of
`rast_edge_setup`, `area_known`; `attr_reciprocal`, `attr_quotient` and `attr_setup_words` in
the model. The module that divided is gone.

**Clocks, measured in simulation:** 28 from `go` to `done` with depth only and 6 for each
attribute more, 64 with all seven, for every triangle (the design: about 30 and 70; before:
148 and 1,048). The reciprocal is ready 38 to 69 clocks after `area_known`, which is at least
100 clocks before attribute setup is started, so no triangle waits for it. Setup of an indexed
triangle with everything on is now about 320 clocks (primitive assembly 103, edge setup 149,
attribute setup 64), where it was about 1,300 this morning and 2,014 yesterday.

**Where the build differs from the text above:**

- The reciprocal takes 38 to 69 clocks, not "66": 1 to 32 for moving the area, 36 for the
  division.
- Multiplier 4 has no registers for its two numbers: "per pixel" goes from its own register
  into the multiplier, which is what puts the step's product beside the second quotient in the
  right clock.
- The value at the top vertex waits for its quotient in a small memory (8 by 32 bits), with
  the half unit of depth and colour already in it.
- Multiplier 2 is 68 by 17 bits, and the sum of its two products keeps bits 33 to 96 of the
  102: a result is 33 bits from bit 64 - n on, so the rest is never looked at.
- If the reciprocal is not ready at `go`, the pipeline waits for it. This cannot happen with
  edge setup as it is; the test bench makes it happen, and it is there for the day edge setup
  is faster.

**The rule, as it came out.** A quotient is the exact one, rounded to the nearest, or the
whole number next to that towards 0: never further, never away from 0, for every quotient
below 2**32 either way (the reciprocal is too small by less than one part in 2**33). That is
the wording agreed, with the direction added. In `design.md` and in the library's text.

**Size:** 32 multiplier blocks in the design (were 24), 14,579 flip-flops (892 more), 21,226
LUTs (124 more). The estimate was 11 blocks in place of 3 and 700 to 1,200 flip-flops more.

**Checks:**

| | |
| --- | --- |
| The model's arithmetic | 41,589 values: every quotient below 2**32 is the exact one or the next towards 0 (1,050 of them the latter); the words are those of the arithmetic measured in the study |
| The reciprocal alone, in simulation | 3,102 areas, every power of two and its neighbours among them; a reset at every clock |
| The pipeline, in simulation | the model's words for 20,000 triangles (8,683 drawn with 32,669 values, 1,341 of them outside 32 bits; 11,317 rejected: no word written); 847 with the reciprocal made late on purpose; one triangle started in the clock the one before is done; a reset at every clock of three kinds of triangle |
| The divider's proof at 34 by 32 bits | passes (13 tasks in all) |
| The whole check | 278 tests in the four formats, the video simulation, 15 proof files: pass |
| On the board | the check against the model in the four formats, 20 rounds each: all ok |

**Timing: 6 of 8 seeds meet 83.33 MHz** (81.36 to 88.26, middle 84.77, mean 84.51), where the
build before had 7 of 8 (79.67 to 87.34, middle 85.28, mean 84.80). The project's rule is 7 of
8, and this build does not keep it. The two seeds that fail do so in paths that were the
design's slowest before and are not in attribute setup: primitive assembly's multiplier (seed
1, which failed before too) and the pixel engine's alpha product, reached from the mode
register's `texture` bit (seed 2). Attribute setup's own slowest path, the list's word into
its register, allows 90.6 MHz in the worst placement. The bitstream on the board is seed 7:
85.08 MHz. Not chased in this step: the two paths want a register each, and primitive
assembly is to be reworked next anyway.

**Later the same day** those two paths were fixed, and then the two that came up after them
(attribute setup's read of the list, which now reads a copy of its own in LUT memory, and the
engine's pixel FIFO, now in LUTs too). Each fixed path left the slow ones and the count stayed
at 6 of 8 (80.35 to 89.14, middle 86.03, mean 85.11). What moved it was primitive assembly:
the vertex buffer has a register on either side there now, and of sixteen seeds 15 meet the
clock (84.65 to 90.54 MHz, middle 88.54; one did not finish routing). Assembly is 24 clocks
with depth only and 96 with everything on, where it was 23 and 103, so setup of an indexed
triangle with everything is about 310 clocks: `hist/2026-12-21-timing-after-reciprocal.md`.

**On the board,** the grid of small triangles, before (the bounded division, this morning)
and after:

| Everything on | Triangles a second | FPGA busy |
| --- | --- | --- |
| As vertices | 3,858, as before | 6 % to 2 % |
| Indexed list | 13,205 to 13,207 | 22 % to 7 % |
| Indexed strips | 16,623 to 17,202 | 28 % to 9 % |

| Shading only | Triangles a second | FPGA busy |
| --- | --- | --- |
| Indexed list | 23,590 to 23,584 | 24 % to 9 % |
| Indexed strips | 32,144 to 34,623 | 33 % to 13 % |

Every row is now held back by the serial line, the strips too (17 bytes a triangle at
300,000 bytes a second is 17,750 triangles). The FPGA's busy time for an indexed triangle
with everything on, pixels included, is about 440 clocks, where it was about 1,390 this
morning and 2,100 yesterday. The demo: 2.80 ms busy a frame, where it was 3.47 and 3.96.
