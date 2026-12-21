# The attribute setup module

*2026-12-20 · stage 3, step 2 of 4 · simulation only · `rtl/rast/rast_attr_setup.sv`*

## The decision

The user's: "go with all four recommendations, proceed with rast_attr_setup". So: exact
for the vertex attributes as sent; colour 8 bits a colour in two words a vertex; all
attributes in one module; the LOD base stays the PC's. Step 1 had been built on those
already, so nothing in the model or the library moved.

## How it works

For each attribute the module reads its three per-vertex values from the list (one word a
vertex for depth, a byte for a colour, two words for S, T, Q), and writes six words back:
the start value, the gradient per row and the gradient per pixel.

- Two sums of two products give `across` and `down`: how the attribute changes to the
  right and downwards, both still times the triangle's area.
- Three divisions by the area give the three results. Each is rounded to the nearest by
  adding half the area first.
- "Per row" is its quotient plus the long edge's step times "per pixel"; the start is its
  quotient plus the value at the top vertex.

One multiplier (50 by 18 bits, from three of the chip's blocks), one divider (a bit of the
quotient a clock, 68 bits), one sum, one thing after another. Edge setup runs first and
hands over what it has: the vertex positions, the area, the direction, the first row, the
long edge's x and step.

**The divisions are the long part, and they have to be long.** A quotient is kept as 32
bits, but the whole quotient must be worked out: the divider gives a bit a clock from the
top, and the bits that are kept are the last to come. So 69 clocks a division, three an
attribute, 250 clocks an attribute.

**A dividend below 0.** The divider takes none. As in edge setup, a multiple of the
divisor is added that the kept bits do not see: area * 2**67. In hardware that is the
dividend's sign taken off the area, written beside the dividend's lower 67 bits; no long
addition.

**The order of the colours.** Red, green and blue at the vertices are packed into six
words, and red's six result words go to those same six places. So blue is worked out
first and red last, and no copy of the per-vertex words is needed.

## What the numbers said

- 8,760 triangles with 32,925 attributes against the model: every word the same. 11,240
  rejected lists: no word written. 1,302 of the attributes had a gradient per pixel that
  32 bits do not hold, and their low 32 bits were right.
- Clocks: 250 for depth only, 760 with texture, 997 with colour, 1,507 with both, 1,762
  with perspective too. The design had said 1,600.
- Size, synthesised alone: 804 flip-flops, 1,180 LUTs, 278 carry cells, 3 multiplier
  blocks. The design had said 600 to 900 and three to five.
- Placed alone, one placement: 109 MHz against the 83.3 needed. A first look only; the
  design's timing comes with the wiring.
- 56 of 56 deliberate faults stopped. Among them: each sign and each swap in the sums, the
  rounding left out or doubled, the top product without its sign, the divider one bit
  short (stopped by the divider's own rule, not by a wrong word), the step with 16 bits
  for 17.
- The divider's proof at the new size, 68 by 32 bits: passes; the divider's whole proof
  file takes 50 seconds with it.

## What went wrong, and what did not

- **The module gave the model's words on its first run**, all 5,000 triangles of it. The
  one failure of that run was the test's own: it asked that a twentieth of the attributes
  have a quotient outside 32 bits, and 3.9% had. I had taken the design's "2.5% around a
  screen, 14% over the whole range" for more than the test's mix gives.
- A first run that passes says little by itself, which is what the deliberate faults are
  for. Two of the 58 changes were not faults and passed, as they should: "per pixel" taken
  without its sign into the product (the low 32 bits are the same), and a wait that only
  costs clocks.
- **Before the first run**, in the test's top: `done` came while the last word was still
  on its way into the list (a word takes two clocks, as in the register block). The top
  now says `done` a clock later. In the register block the drawing starts two clocks after
  `done` for the same reason.
- **The design's size for the start's dividend was a bound, not the largest**: "68 bits".
  Worked out with the limits of dx and dy it is below 2**65.6, so a quotient of 68 bits
  has room to spare, and the sum fits 68 bits with its sign.
- **The reset test would have missed a word written through a reset**: its first form
  reset at every seventh clock, and a write is two clocks in 250. It now resets at every
  clock of a short setup, and that fault is among the 56.

## What is not built

- **Not wired in.** The register block still has no mode bit 12; the design on the board
  is unchanged. `rast_edge_setup` has new outputs that nothing in the design reads yet.
- **No proof of the module.** The words are checked against the model in simulation; the
  model against exact arithmetic in its own test.
- **Nothing to make it faster.** The first rows of a division could be skipped where the
  dividend is short, and the start's products could be made while a division runs. At
  1,762 clocks against the 20,300 that the list takes on the line, neither is needed.

## Angles for a write-up

- Why you cannot have just the low 32 bits of a quotient: long division gives them last.
- Making a dividend positive without adding anything long.
- An order of work chosen so that results can overwrite their own inputs.
- "It passed the first time" is a claim about the test until faults have been put in.
