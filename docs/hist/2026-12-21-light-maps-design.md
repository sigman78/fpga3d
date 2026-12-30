# Light maps: one texture unit visited twice, and a cache split in two

*2026-12-21, on `main`. A design, measurements and a reference picture; no new hardware. The design is
[light-maps.md](../archive/two-textures.md).*

## How it came about

The user: "im seriously thinking about adding multitexturing at least at form which will allow
lightmaps Quake1 style - will it fit? What effect will it has on design (second TMU, cache, etc)?"
Until then the specification had a second texture unit and a second set of texture coordinates as
"No?", with two passes and the multiplying blend mode in their place.

The first answer: it fits, but not as a second texture unit with a cache like the first one's. That
cache is 68 block RAMs, and 52 are free. Trilinear filtering had already shown the other way: send the
pixel through the one unit twice.

## The first proposal for the cache was wrong

It was a small cache for light maps beside the whole one, 64 blocks in four block RAMs. The reasoning:
one block of a light map covers 128 x 128 texels of wall, so few are needed. It was not measured.

The user then asked: "what if we either make texture cache shared or split on 2 - for each TMU?" That
was measured, with all three side by side, and in most scenes the proposal lost to the split:

| Fetches a frame, 24 textures of 64x64 | |
| --- | --- |
| shared, as it is | 480 in the middle, 956 at worst |
| shared, two ways | 190, 205 at worst |
| **split, 512 + 512** | **240** |
| the whole cache and 64 blocks more | 353 |

Two things the reasoning had missed:

- **Light maps are packed, and a surface's neighbours on the wall are not its neighbours in the
  packing.** With the light maps in random places the frame used 201 of their blocks, not a handful.
  Packed in the walls' order it was 112, still more than 64.
- **The walls hardly miss the half they give up.** With textures of up to 128 x 128, going from
  1,024 blocks to 512 costs them 34 to 116 fetches a frame.

**Where the proposal wins.** The first six scenes had no texture too large for half a cache. A review of
the design asked for one. With walls of 256 x 256 the split fetches 800 blocks a frame and the small
extra cache 711; with trilinear filtering 1,548 and 1,242. The walls do miss their half there: 251 and
468 fetches. At 0.1 and 0.3 ms a frame it does not change the choice, and "worse in every scene",
which the first draft said, was wrong.

A fear was too large as well. A shared cache was said to risk the two textures throwing each other out
"on every pixel". It happens, but to about one pixel in a hundred at worst in these scenes. What is
wrong with the shared cache is that its cost moves by up to a factor of four with where the light maps lie.

## What makes the split free

The cache needs to know one thing more, whose block it is, and has one bit to say it with: the top bit
of the place. With one texture that bit comes from the block's number as before, so nothing is lost
when there is no light map. The tag keeps the bit that the place gave up, and with that no change of
mode needs a flush, because a hit is always the right block. The tag's block RAMs have the room.

## A mistake in the first draft

It put the visit's bit in place of bit 9 of the block's number, in the register that goes to the cache.
The cache takes three things from that number: the place, the tag, and the address to fetch from. The
tag would have lost the very bit it was widened for, and the wrong block would have been fetched. The
review found it in the text, before there was any code. The number stays whole now, and the place's top
bit goes beside it, also through a miss to where the fetched block is written.

## Tricks against collisions

The user asked: "is there are tricks to optimize cache thrashing in case of collisions? tags? 2-way?
swizzing cache key?" All were measured, and a cache in which a block can be anywhere beside them, to
see how many fetches are collisions at all. The table is in the design.

The first hash tried was a poor one: it put the block's upper bits onto the place's lower ones, which
moves two textures that collide by a few blocks and leaves them on top of each other. It would have been
wrong to judge hashing by it, so two better ones followed. They were better where the textures lay badly
and worse where they lay well: a texture of 256 x 256, which fills the cache exactly, went from 7 fetches
to 469 with one and 740 with the other. Placing textures well does the same without the risk.

Nothing was added to the design. Two ways in each half stays as the next step if real scenes need it.

## Choices, and whose they are

- One unit visited twice, and the split cache: recommended, agreed by the user.
- The parameter list widened to 74 words and 7-bit places, no mip levels for the light map, and a
  "twice" mode for light brighter than the texture: put to the user as recommendations with the
  question whether to write the design up, and taken with the yes to that.
- A filter bit for the light map alone, and +0x78 and +0x7C for its registers (+0x74 is spoken for by
  the depth bias): decided while writing.

## The reference picture

The first step of the order of work needs no hardware: the corridor in two passes on the board as it is.

| The walls | With their light maps, multiplied |
| --- | --- |
| ![walls](2026-12-21-light-maps-walls-only.png) | ![with light maps](2026-12-21-light-maps-two-passes.png) |

Two things came out of drawing it.

**Seams.** In the light maps alone, faint dotted lines showed where surfaces meet. The design had said to
leave a texel between two packed light maps. It has to be before each and not behind it: in perspective a
coordinate comes out up to a sixteenth of a texel too small, never as much too large.

**A picture that was right and four times too slow.** Every pixel was the model's at the first run, at 6.9
clocks a pixel for the walls where 1.1 was expected. The surfaces were clipped at the near plane only, so
the walls beside the eye reached far past the screen, and the rasteriser walks over what is beside it a
clock a pixel. That was written in the specification as a harmless detail. Clipped to the view, the walls
take 149,000 clocks and not 527,000. It is DEF-11 now.

The clipped picture is not the unclipped one to the bit. Without mip levels the walls differ by more than
one colour step in 2 pixels; with them in 4,264. The mip level comes from a number worked out for each
triangle, and clipping makes other triangles.

## Checks

- `cache_study.py` has eight light map scenes now. The scenes it had before give the same output, line
  for line. Its scenes run side by side in eight processes: half a minute for all fifteen, where the
  seven old ones took 24 one after the other. `collisions` takes under a minute.
- The first version of the measurement, a script outside the repository, and the one in the repository
  give the same numbers for the four scenes that both have.
- The corridor on the board, with and without trilinear filtering, clipped and not, the walls and the light
  maps alone: every pixel the reference model's. A test draws it on the model.
- No RTL was changed, so no proofs and no placements.

## Angles for a write-up

- An estimate by coverage ("one block is 128 x 128 texels of wall") against a count, and why packing
  makes the difference.
- A test that compares every pixel says nothing about time.
- One bit of a cache's index as a policy: the same memory as one cache or as two.
- "The top bit of the place" is easy to say and easy to get wrong: see below.
- A hash of the cache's index undoes good luck as well as bad.
- When a tag has one bit more than it needs, a change of mode costs nothing.
