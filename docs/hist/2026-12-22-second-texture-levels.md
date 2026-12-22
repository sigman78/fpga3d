# Mip levels for the second texture: the choices

*2026-12-22. TEX-36. The design: `../second-texture-mip-levels.md`. The study: `sim/models/lod2_study.py`.*

The second texture was made for light maps, which are drawn large and need no mip levels. A detail texture is drawn small nearly
everywhere, and without levels it is noise.

**What the study corrected.** The design of the first triangle LOD said that its unit "runs once more" for the second texture. It cannot, without
a longer setup: twice 114 clocks, and 163 are there. And the texture cache was expected to be the gain. For a texture of 64x64 it is not: that is 64 blocks
and always fits. For 256x256 it is, 2.3 clocks a pixel in place of 31.

**The cheap way that was not taken.** For a detail texture the second LOD is the first and a constant, and the picture is the same in every pixel,
without a second unit. It is wrong for coordinates that are not a scaled copy of the first ones. The user chose the second unit.

**Trilinear filtering** shows in no number of the study, only in the picture, and there only with coarse grain. The user chose to have it, so that the
second texture can do what the first can.

## Built

The order was the model, the library, then the FPGA against the model. Three things worth keeping:

**A new bit leaked into an old field.** In the model, bit 17 (trilinear filtering of the second texture) sat above the combine mode, which was read with a shift and
no mask: "add signed" became "modulate". The new tests passed, because they combined with "modulate". What showed it was one number of the study, 72 % in place of
81 %, after the study had been moved from its own prototype to the model. The first explanation, a changed setting in the study, was wrong. Comparing the pictures of prototype and model
found it at once: every pixel different with trilinear filtering, none without. There is a test for each combine mode now.

**Two visits can end in one clock.** The engine counts what is on its way, and took off one a clock. A miscount only shows after 64 pixels, as a stop for ever. The simulation now says so
itself: if the count is not 0 and nothing is anywhere for 31 clocks, it is an error. With the fault put back in on purpose, it is found.

**Deliberate faults found four gaps in the tests,** of 18: settings that only cost clocks, mip levels off for a texture that has them, and registers after a second reset.

**An old path became the slowest one by luck running out.** Timing had relied on synthesis noticing that a condition does not matter. What must not be in a path should not be in the source of it.
