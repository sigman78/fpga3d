# The colour combine mode: model and library

*2026-12-22. TEX-26. The design: `../vertex-alpha.md`, part 2. No hardware changed.*

A texture was multiplied by the vertex colour and nothing else, so a colour could only darken. The register `RAST_COMBINE` gives five ways:
modulate, modulate 2x, add, add signed, decal.

## Choices

**One capability bit a part.** The design had one for parts 2 and 3. But part 2 is on the board first, and would have claimed part 3.

**5 to 7 are decal.** Three bits hold eight modes and there are five. What the others do has to be said, or the hardware and the model will differ there.
Bit 2 alone means decal: nothing more to decode.

**Decal leaves the texture's alpha out of the pixel's, in the library.** The texture's alpha has then said how much of the texture there is. If it counted
again, the paint round a logo would be transparent. In the register the two are apart.

**A new register is state that others must know of.** The library draws mip levels as white triangles, which "add" would draw white. So the register is set
aside there and put back. And it is written when a program starts: the one before may have left it on.

## Checked

- 18 new tests. Each mode with every texture part and 30 colours, with expected values written down apart from the model; decal with all 16 alphas, exact at both ends;
  after each of the four combine modes of two textures; an alpha left out is the picture of an alpha of 255, in random states.
- 15 deliberate faults in the model and the library, all noticed.
- The rasteriser's benches pass against a model made without it (`color_combine=False`), until the hardware has it.
