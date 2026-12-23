# Two textures mixed by an alpha, in the FPGA

*2026-12-22. TEX-37, the last of the three parts of `../vertex-alpha.md`, where the table of the sum is. The model step: `2026-12-22-two-textures-mixed-model.md`.*

The first plan for two textures expected three multipliers more for a mix. It took none.

## Choices

**The same three stages twice.** The two textures were combined in two stages: a product and a sum side by side, then a choice among four results. A mix would have
been a fifth, with a multiplier for itself. Written as `base + term * weight / 256`, as the colour combine mode is, it is one more choice in front of the multiplier
that is there. The stage that adds and stops at 0 and 255 is one function for both.

**One stage more, not a longer one.** The choice has a clock of its own.

**The alpha is there already.** The vertices' alpha travels with the pixel, and the second texture's comes with its colour. The one is there in the same stage as the other: one
multiplexer.

## Checked

- 213 rasteriser jobs, 360 other tests. A new test goes through both mixes in all four numbers, nearest, filtered and trilinear, with other settings that must not
  matter, and triangles of one texture and of none in between.
- 18 deliberate faults, 17 noticed. The other: "twice the product" also with one texture on. The product is 0 there, so it changes nothing.
- 14 of 16 placements meet 83.33 MHz. The two others fail in the blitter and in the blend unit, which were not touched.
- On the board (seed 9, 95.50 MHz): random pictures in all three formats, with mixes among them, the corridor, the pictures of parts 1 and 2 and that of the model step, every
  pixel the model's.

## For a write-up

- The second time a feature fits the same sum, the sum is the design.
