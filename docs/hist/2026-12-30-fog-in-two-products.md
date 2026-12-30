# The fog's slow paths

*2026-12-30. Timing only: the same pixels in the same clocks.*

With the setup in two stages, 5 of 16 placements with the fast tools missed the clock, and three of the five in the fog. Two sums there were a product and an addition in one clock:

- **How much fog:** the table's lower entry plus the difference to the upper one times the depth's share. The depth is known long before it is needed, so the product has a clock of its own now, and the unit starts earlier (`rast_fog.sv`, five clocks for four).
- **The colour in the fog:** `c + (F - c) * w / 256`. The difference took one clock, so product and sum had to share the next. As `(c * (256 - w) + F * w) / 256` it is the same number, rounded down once in both, for all 16.8 million cases. But its products need no difference first: they are made in one clock and added in the next. The pipeline is as long as it was.

It costs three multiplier blocks (45 of 156 now), since there are two products a colour part and not one.

Placements of 16 that meet 83.33 MHz:

| | setup in two stages | finer texture coordinates | and this |
| --- | --- | --- | --- |
| standard tools | 15 (82.2 to 92.9, middle 88.9) | 12 (79.9 to 95.7, middle 87.8) | 14 (79.1 to 94.6, middle 89.4) |
| fast tools (`FAST=1`) | 11 (78.6 to 92.7, middle 87.6) | 15 (78.8 to 93.4, middle 87.2) | **16** (83.8 to 95.6, middle 88.9) |

The counts prove little: the finer coordinates have nothing to do with the fog, and with them alone the fast tools went from 11 to 15 and the standard ones from 15 to 12 (one of the four that failed ran out of its time, on a busy machine). This step by itself gave 12 to 14 and 15 to 16. For the standard tools the day's end is what it was before, 14 against 15. That the fog is gone from the slow paths is certain: it was the end of the slowest path in placements of both columns before, and is that in one of 32 now, at 91.8 MHz. What is slowest now is the host's FIFO, the texture filter and the setup, each a little.

The default seed is 10: 91.8 MHz with the standard tools, 95.6 with the fast ones, all other clocks met in both.

Tested by going through all depths for seven tables, by the rasteriser's tests, and with eight deliberate faults (the depth a clock early or late, the two weights swapped, a part's sum with another's, parts swapped, 255 for 256): all found.

On the board with the finer texture coordinates, in one bitstream: `2026-12-30-whole-sixteenths.md` has the results. The demo's floor and the random triangles have fog.
