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
