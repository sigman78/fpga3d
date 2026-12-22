# Light maps in the reference model and the library

*2026-12-21, on `main`. Step 2 of `docs/light-maps.md`. No RTL.*

## What was built

The reference model (`sim/models/raster_model.py`) draws a second texture on a pixel: the registers
`TEX2_BASE` and `TEX2_SIZE`, mode bit 13, the 74-word parameter list, four words more a vertex, the product
of the two textures, and the texture cache split in two while both are on. The library has
`Raster.light_map()` and `uvs2`, and the corridor can be drawn in one pass.

| Two passes, on the board | One pass, on the model |
| --- | --- |
| ![two passes](2026-12-21-light-maps-two-passes.png) | ![one pass](2026-12-21-light-maps-one-pass.png) |

## A model ahead of its hardware

The model is what every RTL bench compares with, and now it could do something that the RTL cannot. Changing
the benches' expectations would have been the wrong way round. The model already took the largest texture and
the cache's size as arguments, since the benches build small ones. It takes `two_textures` too: without it
bit 13 of the mode is not kept, the two registers read 0 and the capability is not there. The benches of
today's RTL make it that way.

## Testing a second texture with the first

The first texture is tested already, against arithmetic written a second time in the tests. So the second one
is mostly held against the first:

- **A white second texture changes nothing.** Same colours, same depths, same counts, for random settings of
  everything else.
- **Over a white first texture, the second looks as it does drawn alone.** 255 times (l + 1), divided by 256
  and rounded down, is l for every l. So this is exact, with size, format, filter, clamping and perspective.

The product itself, the order of the words and the cache are written out by hand or counted a second way. The
model was then broken on purpose in thirteen ways (the wall's filter bit used for the light map, u2 and v2
exchanged, no split, the LOD base written to the list's last word...); the new tests noticed each.

## Found on the way

- **The LOD base is no longer the list's last word.** The library overwrote `words[-1]` for a mip level chosen
  by hand. With the light map's twelve words behind it, that would have been the upper half of a gradient.
- **A block can be right in the half where it was not put.** With one texture on, a block of the cache's upper
  half lies just where the light map's visit looks. The test said "must be fetched"; the model did not fetch,
  and was right: the tag is the whole number of the block.

- **A sum that proved nothing.** One pass fetches 355 blocks, exactly what the two passes fetch, and the first
  text concluded that half a cache is enough. A cold frame fetches every block once anyway. The second frame
  tells: 28 blocks come again, all of the light maps, whose texture is twice their half. (Two passes with the
  shared cache: 56.)

## Checks

- The model's tests: 329 passed, the old ones with their expectations as they were but for the capability
  bits, their count, and the mode bits that are kept.
- `cache_study.py`, plain and `collisions`: the same output as before, line for line.
- One pass against two: at most one colour step a part, where the arithmetic allows two.
- The whole suite: 347 passed, with the benches of the rasteriser, primitive assembly, attribute setup and the
  core run again against the changed model. 18 test files that read nothing of this were passed over.
- The corridor in two passes on the board again, since the program has changed: every pixel the model's. With
  `--one-pass` it says that the board's design has one texture a pixel, and stops.
- `raster.py check` with the model in the board's place, two textures among its random triangles, in all four
  submission formats. It says that the library's calls work, not that the drawing is right: both sides are the model.

## Angles for a write-up

- Using the feature that is tested as the reference for the one that is not.
- Break the model on purpose before believing its tests.
- One pass is not only faster than two, it is a different picture: by one step, in 38 % of the pixels.
