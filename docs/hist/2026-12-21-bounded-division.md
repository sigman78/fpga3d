# The bounded division: attribute setup from 1,762 clocks to 1,048

*2026-12-21. Built, checked in simulation and by proof, placed and routed, and on the board.
No word that setup makes changed.*

## How it came about

The user asked where a triangle's 2,000 clocks of setup go, and the answer was: four fifths
into 21 divisions of 70 clocks. Then: is that precision unrealistic, could a reciprocal and a
multiplication do it? A study (`2026-12-21-reciprocal-study.md`) said yes, at no visible cost
from 32 bits on. And then the user turned it round: "reciprocial is just my proposal out of
thin air - maybe division could be as fast (if bounded)?" It can, nearly, and it changes
nothing that is worked out. "go with the bounded divider, design first, then build."

## What was wrong with the division

Not its precision: its length. The divider made 68 quotient bits to keep 32. The 68 came
from the largest sum there can be (below 2**65.6) and from the way a sum below 0 was made
positive (area * 2**67 added). But the quotients that triangles have are small. Measured on
100,000 triangles, for every value whose gradient fits its 32 bits: a gradient's quotient is
below 2**30 either way, a start value's below 2**32.

Long division works from the top. While the quotient's upper bits are 0, each clock only
moves the dividend one bit along and takes nothing off. If it is known beforehand that the
first 34 clocks are of that kind, the registers can start out as those 34 clocks would leave
them.

## What was built

- **`div_serial`**: a parameter `SKIP` and an input `skip`. A start with `skip` promises that
  the dividend's upper `SKIP + DW` bits are below the divisor; the pair of registers starts
  out moved `SKIP` bits to the left, and `QW - SKIP` clocks are left. Quotient and remainder
  are what the long way gives for the same dividend. With `SKIP` 0, as in edge setup, the
  module is what it was.
- **`rast_attr_setup`**: every sum that is divided gets area * 2**33 added, together with the
  half of the area that was added for rounding (the two do not meet, so it is wires: no
  adder more). If the sum is then from 0 to below area * 2**34, a comparison of 34 bits, the
  division starts with `skip`: 34 quotient bits. Else it is the long division as before,
  with area * 2**67 added as before.
- Either way the low 32 bits of the quotient are those of the true one, so a triangle thinner
  than a pixel, whose words wrap around, gets the words it got; it takes as long as it did.

The model does not change, and no test of words had to.

## Checked

- **The proof** (`formal/div_serial.sby`): four more tasks. With `SKIP` the statement is the
  same (the dividend is the quotient times the divisor plus a remainder below the divisor),
  at 68 by 32 bits with 34 left out, and at two small sizes with a real multiplication; the
  clocks are `QW - SKIP` after a start with `skip`; and covers: a short division with the
  largest quotient and remainder that fit, a long one after a short one. All 12 tasks pass.
- **The divider's test**: two more sizes (68 by 32 with 34 left out; 9 by 5 with 4), three in
  four of the divisions that may take the short way take it, among them quotients at the end
  of what it holds.
- **Attribute setup's test**: 20,000 triangles against the model, word for word, as before.
  New: the clocks are bounded for each kind of triangle, the least must be the one with every
  division short, and a triangle with depth only must also be seen with three long ones.

- **The rasteriser's test** in the four formats counts clocks in three places; they were
  the old numbers and now say 147 for a value where they said 249. Two more waited a fixed
  number of clocks and then reset "in the middle of setup", which was over by then.
- **The whole check** (`make check`): all tests, the video simulation, 15 proof files: pass.

## Numbers

**Clocks of attribute setup** (the test's, exact): depth only 148, where it was 250; all
seven attributes 1,048, where it was 1,762. With no quotient that fits, 250 and 1,762 as
before. Setup of an indexed triangle with everything on: about 1,300, where it was 2,014.

**Placed and routed**: 7 of 8 seeds meet 83.33 MHz (79.67 to 87.34, middle 85.28, mean 84.80);
before, 8 of 8 (84.87 to 87.82, middle 86.13, mean 86.33). The seed that fails has its
slowest path in primitive assembly's multiplier (61 % of it routing); no path of the divider
or of the new comparison is among the slow ones in any seed. The mean is 1.5 MHz lower all
the same, and I cannot say whether that is this change or the placements falling otherwise.
The bitstream (seed 7): 85.98 MHz, 13,687 flip-flops as before, 21,102 LUTs (208 more).

**On the board** (loaded into the FPGA's SRAM; the flash is as it was): the check against the
model in the four formats, 20 rounds each: all ok. The grid of small triangles
(`scripts/bench_grid.py`), before and after, with everything on:

    how it is sent      triangles a second       FPGA busy
                        before      after        before   after
    as vertices          3,858      3,858          9 %      6 %
    indexed, a list     13,470     13,205         34 %     22 %
    indexed, strips     14,442     16,623         37 %     28 %

The first two are as fast as the line lets them be, before and after: there the gain is only
that the FPGA is idle more. Busy clocks a triangle for the list: about 2,100 before, 1,390
after. Strips, which the line does not fill, are 15 % faster (with colours only: 27,988 to
32,144; with colours and a texture: 17,199 to 19,499). The demo: busy 3.47 ms a frame where
it was 3.96.

## What went wrong

- My first bound on the clocks in the test took "4 values" for depth and colours. It is also
  depth with S, T and Q, which are two words a vertex each and take 6 clocks more a value.
  The test told me (1,015 clocks where I allowed 997); the bound is by kind of triangle now.
- The divider's test at the new size had too few divisions that may go the short way (419 of
  3,007): its numbers were made to reach the ends of 68 bits. It got 1,500 more that fit.

## Angles for a write-up

- The fast division was not a better divider. It was knowing something about the numbers.
- Three answers to "division is slow" in one afternoon: is the precision needed (yes), is
  there another method (yes, a reciprocal), is the same method shorter (yes), and the
  cheapest of them was asked for last.
- A change that the reference model cannot see is the easiest kind to check.
