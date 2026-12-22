# Two textures, not "light maps"; and two more ways to combine them

*2026-12-21, on `main`, between steps 4 and 5 of `docs/two-textures.md`. Model, library and documents; no hardware.*

## The name

The feature began as "multitexturing at least at form which will allow lightmaps", and the design, the model and
the library called it that. The user, before the engine was built: "Let's not call multi-texture mode 'a
lightmap' because there are use cases or mixes".

The registers were neutral already (`RAST_TEX2_BASE`, `RAST_TEX2_SIZE`, "two textures" in the mode). Now the rest is:

| Before | Now |
| --- | --- |
| `Raster.light_map(..., twice=True)` | `Raster.texture2(..., combine="modulate2x")` |
| `Textures.add(..., light=True)` | `Textures.add(..., second=True)` |
| the model's `wall` and `light` | `tex1` and `tex2` |
| `docs/light-maps.md` | `docs/two-textures.md` |

Light maps stay where they are meant: the corridor, the cache's scenes. Older entries here keep the old name.

## The combine mode

A name alone gives no other mixes. The design had one bit, "twice the product". It is a field now:

| | | |
| --- | --- | --- |
| 0 | modulate | light maps |
| 1 | modulate 2x | light maps that brighten, detail |
| 2 | add | glows, reflections |
| 3 | add signed | detail |

The proposal was to keep room for the sums and build them later. The user wanted them now, "if thats a small enough
change". It is: a 9-bit sum for each colour part beside the product, and no subtraction for "signed". The sum's top two
bits say whether 128 less is below 0, in range or above 255.

The field has two bits, 15:14, and the old bit 14 means what it meant. Bit 16 is not kept and reads 0. It is there for a
mix by the second texture's alpha, which decals want and which needs more multipliers.

Still missing for detail textures seen from far away: mip levels for the second texture. Bit 8 is kept for them.

## Checks

Every pair of parts that RGB565 can give, 32 x 32 in red and blue and 64 x 64 in green, in all four modes and with
two colours of the pixel, against the formulas. `make test` passes (337). `cache_study.py` gives the tables that the
design has.
