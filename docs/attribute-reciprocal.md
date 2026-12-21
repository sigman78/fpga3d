# Attribute setup with a reciprocal: design

*2026-12-21. A design, written before any model or hardware ("go with the reciprocal, write the
design first"). Nothing in it is built. The clock counts and sizes are estimates; the
arithmetic's numbers are measured (`sim/models/recip_study.py`, way `design`). Three things in
it are the user's to decide; they are at the end, each with a recommendation.*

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

![Attribute setup with a reciprocal](diagrams/attr-recip.svg)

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
- **The four formats.** `gradients` and `positions` are the PC's words, exactly rounded, and
  stay. `vertices` and `indexed` are the FPGA's. The same triangle sent in two formats can
  then differ by a depth step at one pixel in a million or so. Every check compares the board
  with the model in the same format, so the checks stay pixel for pixel.
- **Edge setup** says when the area is known (one more output).

## Not in this design

- Edge setup and primitive assembly: 149 and 103 clocks, the next two steps, both exact.
- Setup of the next triangle while this one is drawn.
- The reciprocal faster than 66 clocks (it need not be, until edge setup is under that).
- The LOD base, still the PC's.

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

## For the user to decide

1. **The pipeline or the one multiplier.** Recommended: the pipeline. It is the larger piece
   of work (four multipliers, a module written anew) and gives about 70 clocks; the other
   gives about 180 and is nearer to what is there.
2. **The rule's new wording.** Recommended: "each of an attribute's three quotients is
   within 1 in its last bit of the exact quotient; nothing is promised for a triangle thinner
   than a pixel". Measured: holds for 1.2 million values.
3. **The divider's short start.** Recommended: keep it in `div_serial`. It is proved and
   costs nothing where it is not used; taking it out again is more change than leaving it.
