# Colour in perspective, in the FPGA

*2026-12-22. ATT-07 and VTX-11. The design is `../perspective-colour.md`; the model step: `2026-12-22-colour-in-perspective-model.md`.*

The worry was a clock a pixel. There is none: each pixel was divided already, and the colour only waited beside it.

## Choices

**One way for a colour.** Linear colour goes through the same shift and multiplier, divided by 1 (`n = 7`, `r = 65536`). So there is one choice, of `n` and `r`, in front, and none at
the end where the colours come out. What was drawn before is drawn the same, to the bit.

**A module of its own**, `rast_persp_color.sv`. The division gives it `n` and `r`, and it keeps them in its own registers. The colour comes out two clocks after u and v, which the
pipeline had to spare, and those two clocks are what the copies cost. The design had named this fan-out as the risk; it did not become one.

**A step of its own in primitive assembly.** The one that makes S and T takes six clocks a value. The colours have two clocks a part: a product is 8 bits by 32, and the next
part's word is asked for while the last one is written. The estimate was 22 clocks a triangle, and it is 12, or 18 with alpha.

**Only for indexed triangles, decided in one place.** `rast_regs.sv` makes one signal from the mode's three bits and "this triangle came by its indices". Everything after that asks
for this signal and not for the mode. A triangle sent on `RAST_PARAM` with the bit on is linear.

## Checked

- 223 rasteriser jobs, 10 of them new, the core bench and the other tests. The new test draws all of it in turn: no texture, one and two; with and without alpha; vertices so far
  that a colour is stopped at 255; and linear triangles in between. The test of the lists compares all 80 places after each triangle, now with the new bit among the random modes.
- 29 deliberate faults, all noticed. "No stop at 255" was at first noticed only by the new module's own bench: the pictures had very far vertices, but no pixel came close enough to
  one. Now a triangle has an edge between two of them, down pixel centres, and 334 colours are stopped. Two are still noticed by the module's bench alone: no stop at 0, and a
  stop for linear colours too.
- 15 of 16 placements meet 83.33 MHz (82.00 to 93.00). The one that does not fails in attribute setup's first multiplier.
- Size: 875 LUTs more as synthesised, 774 flip-flops and 4 multipliers.
- On the board (seed 13, 93.00 MHz): random pictures in all three formats, the floor of the design's picture with two textures and with colours alone, the corridor and the earlier
  pictures, every pixel the model's. A small textured triangle takes 338 clocks linear and 350 in perspective.

## For a write-up

- "Costs a clock a pixel" and "costs a multiplier" are different prices. In a pipeline that is already long enough, the second buys off the first.
- The estimate of the setup was too high because it counted reading, multiplying and writing one after another. They overlap.
