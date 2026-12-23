# Two textures mixed by an alpha: model and library

*2026-12-22. TEX-37. The design: `../vertex-alpha.md`, part 3. No hardware changed.*

Two textures could be multiplied or added. Now one can turn into the other: by an alpha at the vertices (grass that becomes sand), or by the second
texture's own (moss on a wall).

![Both, on the model](2026-12-22-two-textures-mixed-model.png)

## Choices

**The library keeps two lists.** `COLOR_COMBINES` is `COMBINES` and decal, and a mode's number is its place in the list. Two more in `COMBINES` would have moved
decal from 4 to 6. So `texture2()` has a list of its own, `TEXTURE_COMBINES`.

**No alpha is an alpha of 255.** That is what the hardware has on those wires already. The other choice, that the library refuses such a triangle, would
make a scene fail for one triangle without alpha. It shows the second texture alone, which is easy to see.

**The mix takes the vertices' alpha as it comes.** Without the constant alpha, or a fading wall would also change its texture.

**6 and 7 are 4 and 5.** One bit says "mix", one says by which alpha: nothing more to decode.

**Decal and the mix are one function in the model.** Decal goes from the vertex colour to the texture by an alpha, the mix from one texture to the other.

## Checked

- 18 new test runs (8 tests; some for each submission format or colour combine mode). All 256 vertex alphas and all 16 of a texel, exact at both ends, against
  numbers worked out apart from the model; the mix follows the plane through the vertices' alphas; each colour combine mode after a mix.
- The second texture's alpha had never been looked at by a test, since nothing used it. Now: over a first texture of one colour, a mix by it is the same
  picture as that texture alone, drawn as decal on that colour. In random states, all texel formats, filtering, mip levels and perspective.
- 16 of 17 deliberate faults noticed. The other changed nothing: the library then refused a wrong name one line later.
- The FPGA's design as it is, against the model made without the mix (`texture_mix=False`): 208 of 208 rasteriser jobs, and the core bench.

## For a write-up

- Two features that are the same sum make a test for each other: neither needs its expected values written down.
