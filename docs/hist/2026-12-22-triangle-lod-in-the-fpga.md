# The triangle LOD, made in the FPGA

*2026-12-22. GEO-18, the step after the study: model, library, RTL, board. Design and arithmetic: `../triangle-lod.md`.*

The PC sent one more word with each triangle that has mip levels, the triangle LOD, and worked out a logarithm for it. A unit
beside edge setup makes that word now. An index stream is only indices, in every mode (DEF-10).

## What came out otherwise than designed

- **Two shifts in place of twenty.** Cutting every number by itself was the study's way. One shift for the six differences and one for
  the four N is as good, since only the largest counts.
- **The log2 got a table.** With the plain one (the bits below the first 1 as the fraction) the word was up to 3/16 below the PC's, and a
  test of trilinear filtering noticed. 32 entries correct it. The test was not loosened.
- **The unit does not read the list.** The first version did, in 18 clocks, through attribute setup's copy, which is among the
  slow paths. Two memories of its own that listen to the list's writes are smaller and take no clock. 132 clocks became 114.
- **The word has a way of its own into place 61.** Edge setup is writing the list when it is done. By the common way one of
  the two could have been lost without a word.

## Version 1 is dropped

The user: old designs need no support. The library drives version 2 of the registers and refuses another with a message. The probes
for designs with half of triangle setup are gone, and so is the second mode bit that the entry of the triangle formats, earlier the same
day, says is always written. `pc_setup` stays: obsolete, but it is what the FPGA's setup is checked against.

A picture sent as `pc_setup` and one sent as `indexed` can now differ by a step of a colour with trilinear filtering, since the
PC's word and the FPGA's can be a sixteenth apart. `unindexed` and `indexed` are the same bit for bit.

## Found by the tests

- A sign lost in `18'({third, 1'b0})`: a concatenation has none. The first triangle showed it.
- A triangle begun in the very clock in which the one before was done: the old word came out as the new one's.
  The test that starts anew at every clock found it. It cannot happen in the rasteriser as it is.
- Of the first eleven deliberate faults in the unit three were not noticed. Two were at the exact limit of what counts as rounding, which
  random triangles never hit; there are triangles made for it now. The third was a condition that did nothing, and went.
- Twelve deliberate faults in the wiring (a thirteenth, later, showed that the assertion on the timing does fire): all twelve seemed to pass. The script that ran them did not look at the cases' results:
  outside pytest cocotb's runner only writes them down. With that mended ten were noticed. The eleventh, no reset of the new
  register, has a test now. The twelfth lets the word wait for the list, and at the clocks there are it never has to.

## On the board

15 of 16 placements meet the clock, the best at 94.51 MHz; loaded into SRAM, and then written to the flash, which
had a version 1 design that the library now refuses. Everything compared with the model was the same, every pixel. With everything on, 17 % more triangles a second as an indexed list and 13 % more as
strips: two bytes fewer of 21 and of 17, and no wait for a word after an index. The numbers are in `../triangle-lod.md`.
