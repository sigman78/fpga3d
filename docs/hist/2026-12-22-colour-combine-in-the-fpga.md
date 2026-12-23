# The colour combine mode in the FPGA

*2026-12-22. TEX-26. The design and the table of the sum: `../vertex-alpha.md`; the model step: `2026-12-22-colour-combine-model.md`.*

Five modes, and one multiplier for each of red, green and blue, which was there already.

## Choices

**Written as one sum, the modes stop being five things.** `base + term * weight / 256`: each mode is a choice of three operands. "Without texture" is one
too, with a weight of 0, so the choice that was behind the product went away.

**A stage for the choice.** The colour's product had been the slowest path twice, both times for a choice in the same clock. Now the choice, the product and the sum have a clock
each. It was the part of the design that was expected to be hard for timing, and 16 of 16 placements meet the clock, where 14 did. (Part of that can be luck: placements
differ by several MHz for no reason. The firmer sign: no register of these three stages is among the 20 slowest in any of the 16.)

**The same for the alphas.** One that is left out is 255 in front of the product.

**No subtraction for "less 128".** It turns bit 7 over, and what was below 128 is negative.

## Checked

- 347 tests in the repository's own run, and after the last changes to the rasteriser's tests all of those again, in every configuration. Among them one that goes through the five modes with no, one and two textures, these in each of their modes, with
  what comes behind: fog, blending, alpha test, trilinear filtering.
- The speed test draws in every mode: not a clock a pixel more.
- 17 deliberate faults. Two were not noticed at first. That a reset clears the new register: it had not been added to the list of registers that the reset
  test goes through, and a simulation starts with zeros. And the modes 5 to 7, which are decal: only a test with random words went there. Both are tested now.
- On the board: random pictures in all three formats, the corridor, the smoke of part 1, and the picture below, every pixel the model's.

![The modes](2026-12-22-colour-combine-modes.png)

## For a write-up

- Look for the one sum before building the multiplexer.
- A list of "all registers" in a test is a list that somebody has to add to. A deliberate fault finds out who did not.
