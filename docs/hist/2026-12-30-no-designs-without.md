# One kind of design

*2026-12-30. The question came up while the documents were put in order; the user: "Cleanup python model too".*

## What was there

Until 2026-12-22 the rasteriser got something new every day or so, and the bitstream on the board was often a step behind the library. So each new thing got a bit in `RAST_CAPS`, a function `has_...(link)`
in `raster.py`, and a way round where the bit was 0: a demo with a plainer lamp, a second texture without mip levels, colour that stays linear. The reference model could be made without five of them, so that this could be tested.

With version 3 of the registers all that came to an end without anybody noticing. The library refuses a design of version 1 or 2, every design of version 3 has all fifteen, and the RTL has no parameter to leave one out. The ways round were
there for boards that would have been turned away at the door.

## What was taken out

- **The model:** its five switches (`two_textures`, `vertex_alpha`, `color_combine`, `texture_mix`, `perspective_color`).
- **`raster.py`:** the twelve `has_...()` functions, the ways round in `texture2()`, `perspective_color()`, the demo and `check`, and the demo's plainer lamp (`texture_glow`).
- **`gpu.py`:** the capability that each of `FEATURES` could name.
- **Tests:** the parts about designs without something, one of them a test of its own. Another, of the graphics interface, now tests that such a design is refused.

The register stays, and `raster.py caps` still says what a design has, an old one too. In the place of all the questions there is one: `wrong_version()` now also refuses a design that lacks one of the fifteen, before anything is sent. Before,
such a design would have been drawn on with less, silently in most cases. A capability that comes later gets bit 15, and whoever adds it decides whether the library can do without.

## How it was checked that nothing else changed

`demo` and `check` have no tests of their own. Before the change every word that they send was recorded, with the models in the place of the board and a clock that goes on by itself: four seeds of `check` and two kinds of demo,
47,522 writes. Afterwards the same words came in the same order. `check` draws random numbers as it goes, and a condition such as `pick < 0.32 and blending` may lose its second half only because that was always true. Six pictures of the model (the corridor in one pass and in two,
three workloads, the Quake level) are the same files as before.
