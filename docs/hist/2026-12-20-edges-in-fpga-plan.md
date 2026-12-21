# Interpolation by gradients stays; a design for edge setup in the FPGA

*2026-12-20 · a decision and a design document, no code · `docs/edge-setup.md`*

## The decisions

The user asked whether, once the FPGA sets a triangle up from its vertices, working each
pixel's attributes out with weights (barycentric) would make the FPGA's math simpler than
working out gradients. The answer was: the setup, yes; the FPGA, no. Then: *"ok keep
stepping, merge setup-spike and document & merge doing edges in fpga"*.

I read the last part as: write the design for the edge setup step down and merge the
document, and did not start on the hardware. If the hardware was meant, it is the next
thing, in the order the document gives.

## Why interpolation by gradients stays

| | By gradients | Weights for each pixel |
| --- | --- | --- |
| Setup, a triangle | about 70 multiplications and up to 21 divisions | about 10 multiplications, 1 division |
| That costs | one multiplier, one divider, a longer list of gradients | the same pieces, a shorter list |
| A pixel | 7 additions | 14 to 16 multiplications of about 32 by 32 bits |
| That costs | 7 adders, there and proven | some 56 of 156 multiplier blocks, in the path where the clock is tight |

(Estimates, nothing built.) Setup is work done once a triangle, in order, on shared parts,
in a gap that the serial line makes thousands of clocks long. A pixel's work needs its own
parts every clock. And weights would not take the edge setup away, unless the walk along
rows were replaced too.

## What the design says

The PC sends the vertices' x and y, six words, in place of nineteen of edge parameters:
20% fewer bytes for a triangle with everything, 47% for one with depth only. The FPGA works
the nineteen out with eight multiplications and six divisions, about 150 clocks. Two
simplifications against what the library does today, found while writing it:

- no greatest common divisor: counting an edge's remainder in 1/dy of a pixel fits 16 bits
  by itself;
- no signs in the division: dy * 65536 added to the dividend makes it positive and changes
  only bits of the quotient that are not kept.

Checked before it went into the document, in Python: 144,265 edges through 28 million rows,
the same x in every row as with the library's words.

One thing I had said earlier and took back here: that a reciprocal of the area to 32 bits
would do for step 3. The study has depth words up to 3 off with it, and the rule says 1. A
division for each word is exact and there is time for it.

## Also in this step

`setup-spike` merged into `main`, after the full check from scratch that the faster loop's
rule asks for before a merge. It carries the two commits of the faster loop with it, on
which it was built.

## Angles for a write-up

- Where complexity is cheap (once a triangle, in order) and where it is dear (every pixel,
  every clock).
- A promise that turns into a proof: "the PC keeps n below d" becomes "a remainder is below
  its divisor".
- Two tricks that fall out of asking what the hardware needs and not what the software did.
