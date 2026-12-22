# Two more blend modes on the one multiplier (BLD-10, BLD-16)

*2026-12-21, on `main`. The multiplying blend mode and the premultiplied alpha blend mode.
Neither needed a multiplier: the blender's one product a colour part does all four modes,
and the mode only chooses its operands.*

## How it came about

The specification's first missing item read "a multiplying blend, and with it a table of
blend factors". The user asked what table, and why. There was none: the writer had meant the
general form of blending, a source factor and a destination factor each chosen from a list
(`glBlendFunc`), and had bundled it with the one mode that was wanted, because a third mode
bit looked like a special case. The user's word on the term: do not say "table" there; say
blend modes, or a configuration (glossary, and the specification's BLD-11 reworded as
"configurable blend factors").

Looking at the blender to answer "why do we need it" gave the answer "we do not". It has
one multiplier for each of red, green and blue and computes `there + term * weight`. The
general form needs two products a part. The user then asked the question that settled the
design: "can we implement premult alpha the same way w/o adding new multiplier?" It can.
Asked whether to build both with premultiplied alpha defined as not drawn in fog: "yes,
build both blend modes, fog off for premult".

## What was built

`RAST_BLEND` bits 10:9 are the blend mode; bit 9 alone is additive, as it was, so nothing
that existed changes its meaning and the version in `RAST_CAPS` stays 1. Capability bit 8
says the two new modes are there.

    weight = alpha + alpha[7]                                    0 .. 256
    0 over:           there + ((part - there) * weight >> 8)
    1 additive:       min(255, there + (part * weight >> 8))
    2 multiplying:    there * (part + part[7]) >> 8
    3 premultiplied:  min(255, part + there + (-there * weight >> 8))

In `rast_blend.sv` these are one expression, `base + (term * weight >> 8)`, stopped at 255:

| Blend mode | base | term | weight |
| --- | --- | --- | --- |
| over | there | part - there | the alpha |
| additive | there | part | the alpha |
| multiplying | 0 | there | the pixel's own part |
| premultiplied | there + part | -there | the alpha |

The stage before the multiplier chooses the three. What it cost: `base` is nine bits where
it was eight (the premultiplied sum), with an adder beside the subtraction that "over"
already had there, not after it; the weight is now one for each part, because multiplying
takes the pixel's own red for red; and the last adder is one bit wider. Multiplier blocks:
32 before and after. About 250 LUTs.

The choices:

- **Multiplying takes no notice of the alpha.** The mix is what is there times the pixel. A
  version that also goes by the alpha (part of the way to the product) would be a second
  product. The alpha test still sees the alpha, so a light map can have holes.
- **White is exactly "leave it".** The pixel's part is widened from 0..255 to 0..256 the way
  the alpha is, so 255 leaves what is there to the bit, and 0 gives 0.
- **A premultiplied pixel is not put in fog**, in the hardware, whatever the mode register
  says. Fog moves a pixel's colour towards the fog's colour before blending; a transparent
  premultiplied pixel has colour 0, would get some of the fog's colour, and that would be
  added to the picture as a faint rectangle round every sprite. Doing fog rightly there
  means scaling the fog's share by the alpha, a product more in the engine. One flip-flop
  and a gate in `rasteriser.sv` (`fog_e`) instead, and the model says the same.
- **The texture is multiplied on the PC.** `texture_words(..., premultiplied=True)` and
  `Textures.add(..., premultiplied=True)` multiply every texel's colour by its alpha as the
  word keeps it, in each mip level after the level's own mean is taken, so a level's colour
  is the plain mean of the multiplied colours it covers.

Multiplying in fog is left to the program: a second pass over a fogged wall should fade to
"leave it", which is a white fog colour for that pass. Written into the library's and the
notes' text, not enforced.

## How it was checked

- The model by what the modes must give, not by its own arithmetic: multiplying by white
  leaves every word, by black gives black, in between is within the weight's rounding of
  `there * part / 255` and never above what was there, and the alpha changes nothing;
  premultiplied at alpha 255 is the pixel, at alpha 0 the sum stopped at white, in between
  the formula, and it agrees with "over" drawn with the unmultiplied colour to within the
  rounding of the two. In fog: every mode's pixel changes with the fog but the
  premultiplied one's. The library's names, and the texture multiplied in two mip levels.
- The blender by itself (`test_rast_blend.py`): 300 pixels a run against an independent
  formula, three alphas for multiplying and seven for premultiplied, with the memory ready
  or stalling.
- The whole rasteriser against the model: the blended tests now pick among all four modes,
  and `any_parameters` writes the two new mode values. With the fog exception taken out of
  the hardware on purpose, `blended` fails in all three of its runs.
- `make check`: 296 tests; the blender's proof (`formal/rast_blend.sby`) ran again and
  passes.
- 16 placements: 16 meet 83.33 MHz, 87.34 to 94.71, middle 90.82. The mix stage is not
  among the slow registers of any placement.
- On the board (seed 7, 93.70 MHz, SRAM): `raster.py caps` shows `blend_modes`; `raster.py
  check`, 20 rounds, seed 915, in each of the four submission formats, drawing with all four
  blend modes: all ok.

## In the demo

Asked for the same day ("run demo with new blending modes"), so the demo got both:

- **Shadows, multiplying.** Under each solid (and under the ball of glass) a square lies a
  little above the floor, with a 32 by 32 texture that is white at its rim and 0.4 of white
  in the middle (`texture_shadow`, `draw_shadow`). It is drawn after the floor and the
  solids, with the depth test on and the depth write off, so the solids hide it; clamped;
  and in a white fog, so a far shadow fades to "leave it". Two triangles each.
- **The lamp, premultiplied alpha.** The additive glow became one rectangle whose texture
  (`texture_lamp`) has a bright ball with alpha 15 and, round it, an orange light with
  alpha 0. In the premultiplied blend mode the ball covers what is behind it and the light
  is added: two effects that needed two blend modes, or two rectangles, before. For that
  the texture's colours are premultiplied as they are made, which
  `Textures.add(premultiplied="given")` says: nothing is multiplied again, and a mip level
  is the plain mean of what it covers.

On a design without capability bit 8 the demo draws the additive glow and no shadows, as
before. `--no-shadows` leaves the shadows out.

On the board: 18,000 frames in 302.7 s (59.5 a second), 104 triangles and 110,100 pixels a
frame, 3.30 ms busy (2.97 ms before the shadows: about 9,400 more pixels, all blended).
`test_the_demo_s_shadow_and_lamp` checks the shadow on the model (darkest in the middle,
untouched at the rim, nowhere brighter) and the lamp's texture.

## Left open

- BLD-11, configurable blend factors: still "missing" in the specification, with the note
  that it needs a second multiplier a part. Nothing asks for it.
- Fading a premultiplied thing as a whole needs the colour made darker as well as the
  constant alpha lowered; the library says so and does not do it for the program.
