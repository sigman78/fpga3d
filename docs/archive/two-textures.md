# Two textures on a pixel: design

*2026-12-21. A design, written before any model or hardware. The user's question was
multitexturing "at least at form which will allow lightmaps Quake1 style - will it fit?"; the
split of the texture cache is the user's idea ("make texture cache shared or split on 2"), and
the user asked for this text ("yes, write up the split cache design"). The cache's numbers are
measured on the model (`sim/models/cache_study.py`). Clock counts and sizes marked "estimate"
were read off the code as it was, before anything was synthesised. Since the same day it
is built, and since 2026-12-22 on the board: all six steps of "The order of the work". What was built and
measured is described at the end.*

*On the same day the user asked not to name the whole after its first use ("let's not call
multi-texture mode a lightmap because there are use cases or mixes"), and for two more ways to
combine the two textures. Until then this file was `light-maps.md`, and entries in `hist/` and the
worklog still call it that. Where the text below says wall and light map, that is the case it was
designed and measured with: the first texture and the second.*

*Items of `gpu-spec.md`: TEX-02 (two textures a pixel), ATT-10 (the second texture coordinates),
TEX-34 (the split cache), TEX-35 (how the two are combined), VTX-07 to VTX-10.*

## In short

- A pixel takes a texel of a first texture and one of a second, and combines them: their product,
  twice that, their sum, or their sum less a half.
- There is still **one texture unit**. A pixel visits it twice, one clock after the other, as a
  pixel with trilinear filtering does today.
- While two textures are on, **the texture cache is split**: 512 blocks for the first, 512 for the
  second. While one is on it is what it is now, 1,024 blocks. No block RAM is added.
- About 2.2 clocks a pixel (estimate, from trilinear filtering's 2.20 measured), against 3.7 for
  two passes with the multiplying blend mode (BLD-10), and the vertices are sent once, not twice.

## What it is for

| Use | Combine mode | |
| --- | --- | --- |
| Light map: how much light falls on a wall | modulate, modulate 2x | The case below |
| Glow, reflection, a lamp's cone on a wall | add | |
| Detail texture: a fine grain over a coarse picture | modulate 2x, add signed | With its mip levels (TEX-36), or far away it shimmers |
| Decal, one ground turning into another | a mix by the second texture's alpha | Not in this design: that alpha is not used |

## What a light map is

A second, coarse texture that says how much light falls on each part of a surface. In Quake one
of its texels covers 16 x 16 texels of the wall. Many surfaces' light maps are packed into one
texture, so each vertex needs a second pair of texture coordinates, u2 and v2. The light map is
filtered bilinearly and has no mip levels: it is nearly always enlarged.

## Why this way

| | Clocks a pixel | Block RAMs more | Bytes a triangle, long strip |
| --- | --- | --- | --- |
| Two passes with BLD-10: works today | 1.11 + 2.59 | 0 | 42 |
| **One texture unit, two visits, split cache** | about 2.2 | 0 | 30 |
| Two texture units, split cache | about 1.1 | about 4 | 30 |

(Bytes: perspective, no vertex colour, mip levels on the wall, block headers left out. A vertex
is 18 bytes with one texture and 26 with two; an index is 2, a triangle LOD 2.)

The link is what is short, not clocks. At 60 frames a second there are 5,000 bytes a frame, about
165 such triangles, or about 120 in two passes. A screen of 320x240 drawn one and a half times over
is about 3.0 ms of the 16.7 at 2.2 clocks a pixel.

One pass is also the better picture. The product is made with 8 bits a part, before fog and
dithering; the second of two passes multiplies what was already cut to RGB565. Fog and the alpha
test need no care, where a second pass needs a white fog colour.

A second texture unit (TEX-33) would save a clock a pixel that nothing is short of. It would have
the same registers, vertices and split cache, so it can follow later without a change to a program.

## The split cache

### Shared or split

Both textures are needed for every pixel, one straight after the other. The cache is direct
mapped: a block has one place, so if a wall's block and a light map's block have the same place,
each throws the other out at every pixel.

Fetches a frame, in a corridor with a light map on everything, 76,800 pixels; the middle of eight
places of the light maps in the memory, and the worst:

| Scene | shared, 1,024 | shared, 512 x 2 ways | **split, 512 + 512** | 1,024 and 64 more | no light maps |
| --- | --- | --- | --- | --- | --- |
| 8 textures of 64x64 | 486 (1,977) | 101 (115) | **145** | 238 | 44 |
| 24 of 64x64 | 480 (956) | 190 (205) | **240** | 353 | 159 |
| 8 of 128x128 | 942 (1,511) | 485 (517) | **606** | 734 | 540 |
| 16 of 128x128 | 851 (1,692) | 663 (682) | **755** | 868 | 674 |
| 4 of 256x256 | 984 (1,268) | 651 (675) | **800** | 711 | 517 |
| 4 of 256x256, trilinear on the walls | 1,755 (2,252) | 1,216 (1,219) | **1,548** | 1,242 | 1,048 |
| 24 of 64x64, trilinear on the walls | 707 (1,244) | 296 (308) | **359** | 424 | 230 |
| 24 of 64x64, light maps packed in the walls' order | 335 (1,228) | 203 (250) | **284** | 315 | 168 |

A fetch is about 0.94 microseconds, so the split's column is 0.14 to 1.45 ms a frame.

- **Shared, as it is now,** works, but what it costs depends on where the light maps happen to lie.
- **Shared with two ways** fetches least. It needs a second tag comparison and a choice between two
  words behind the memories, on one of the paths that have been slow. It saves 0.04 to 0.15 ms,
  and 0.3 ms in the scene that is hardest on the cache.
- **Split** costs the same wherever the light maps lie: neither texture can throw the other out.
- **A small cache for light maps** beside the whole one was the first proposal, with 64 blocks. It
  takes four block RAMs more and is worse than the split wherever the walls' textures are 128x128 or
  smaller.
- **Walls of 256x256 are where the split is weakest.** One such texture is 1,024 blocks without its mip
  levels, twice a half. There the small cache is better, by 0.1 ms, or 0.3 ms with trilinear filtering.
  That is not enough to spend block RAMs on; it is a reason to prefer 128x128 on lit walls.

One made-up scene with nothing drawn over anything else. It is enough to choose between these; it
does not say what a real level would fetch.

### Against collisions

The split keeps the two textures apart. Blocks of one texture, or of two walls' textures, can still have
one place. The usual remedies, on the same scenes (`cache_study.py collisions`), the middle of eight
places of the light maps and the worst:

| Fetches a frame | 8 of 64x64 | 24 of 64x64 | 8 of 128x128 | 4 of 256x256 |
| --- | --- | --- | --- | --- |
| shared | 486 (1,977) | 480 (956) | 942 (1,511) | 984 (1,268) |
| shared, the best of three hashes in each scene | 173 (1,050) | 260 (1,353) | 531 (1,863) | 720 (1,177) |
| shared, a victim cache of 8 blocks | 135 (164) | 244 (252) | 655 (669) | 716 (744) |
| shared, 2 ways | 101 (115) | 190 (205) | 485 (517) | 651 (675) |
| **split** | **145** | **240** | **606** | **800** |
| split, the best and the worst of three hashes | 126 to 197 | 235 to 296 | 483 to 662 | 812 to 905 |
| split, a victim cache of 8 blocks for each half | 128 | 222 | 589 | 777 |
| split, 2 ways in each half | 147 | 212 | 457 | 730 |
| split, a block can be anywhere in its half | 48 | 72 | 547 | 863 |

- **The tag** only says that a collision has happened. More bits in it change nothing.
- **A hash of the place** (its upper bits XORed with bits of the block's number above it) helps one
  scene and harms the next, and which hash is best changes too. Without light maps, one of them takes
  eight badly placed textures from 1,780 fetches to 0, and one 256x256 texture, which fits exactly today,
  from 7 to 469. The library decides where textures lie, so it can do this without a hash.
- **A victim cache,** the last few blocks thrown out, kept a little longer, does a great deal for a
  shared cache and at most 12 % for the split. It wants a comparator for each of its blocks.
- **Two ways** are the general remedy, and on top of the split save up to 0.14 ms a frame.
- **What is left** is of two kinds. With textures of 64x64, two thirds of the split's fetches are
  collisions among the walls. With 128x128 and more, most are there wherever a block may go: half
  the cache is too small for them, and nothing in this table changes that. ("Anywhere" throws out what was
  used longest ago, which can do worse than fixed places when what is needed does not fit.)

So: the plain split, and textures placed well. If real scenes spend more than about 1 ms a frame on
fetches, two ways in each half is the next step. Two texture units on one shared cache (TEX-33) could
not do without it.

### How

A block's place in the cache is the lowest 10 bits of its number today. With two textures on, the
top one of those ten says whose block it is. `block` is the block's whole number, 18 bits:

    one texture     place = block[9:0]
    two textures    place = {visit is the light map's, block[8:0]}
    tag             block[17:9], and "there is a block"        both ways

- **The place is a thing of its own beside the block's number,** where today it is a part of it. The
  number has to stay whole: the tag is compared with it, and the block is fetched from the memory by
  it. So a lookup brings one bit more for each of its four words, the place's top bit. When a lookup
  misses, that bit is kept with the number of the block that is wanted, and the fetched words and the
  tag are written to the place it says. Without that a block would be put where the lookup that
  missed does not look, and it would miss for ever.
- **The tag keeps bit 9 of the block's number,** which the place no longer always says. A tag is
  then 10 bits, 9 now, in the same block RAMs (1,024 of up to 18 bits).
- **No flush when the mode changes.** The tag and the place's lower nine bits are always the whole
  number of the block, so a hit is the right block whichever way it was put there. A block may be in
  the cache twice, once in each half; that wastes a place and nothing else, and a flush empties all.
- **A pixel's own four blocks never throw each other out,** as now: they differ in the lowest two
  bits of their numbers, which the place always has.
- **The two textures cannot block each other.** A visit is answered by itself, and once answered it
  is not asked again.
- **Where the bit is chosen.** In stage 26, where the engine adds the texture's address to the
  texel's place: the sum's bit 9 or the visit's bit, into a register beside the one for the block's
  number. The choice is one LUT behind the middle of an 18-bit carry chain, not behind its end.
- **The block RAMs stay in their groups** and keep their names, so `scripts/ram_floorplan.py` is
  unchanged.

`Textures` places textures one after the other, so up to 1,024 blocks share no place. With two
textures on, that holds for 512 blocks of each kind; `crowded` has to count them apart.

## What a program sees

### Registers

| Register | Bits | |
| --- | --- | --- |
| `RAST_MODE` +0x0C | 13 | Two textures. Counts only with bit 4, texture |
| `RAST_TEX2_BASE` +0x78 | 23:6 | The second texture's address, a multiple of 64 |
| `RAST_TEX2_SIZE` +0x7C | 3:0, 7:4 | Its width and height, as powers of two |
| | 8 | Its mip levels follow it (TEX-36, `second-texture-mip-levels.md`; at first not kept) |
| | 10:9 | Its texel format, as in `RAST_TEX_SIZE`. Its alpha is not used (but by a mix: TEX-37, `vertex-alpha.md`) |
| | 12:11 | Clamp u2, clamp v2 |
| | 13 | Bilinear filtering of the second texture |
| | 15:14 | The combine mode (below) |
| | 16 | Not kept, reads 0: free for more combine modes. (TEX-37 takes it: `vertex-alpha.md`) |
| | 17 | Trilinear filtering of the second texture (TEX-36) |
| `RAST_CAPS` +0x68 | 9 | The design has all this |

+0x74 is left for the depth bias (DEP-08). With bit 13 of the mode off, every word means what it
means now, so the version in `RAST_CAPS` stays 1.

The second texture has a filter bit of its own because `RAST_MODE` bit 5 is the wall's: walls in blocks
under smooth light is how Quake itself looked.

### The two combined

For each of red, green and blue, 8 bits each, `a` of the first texture and `b` of the second:

    0  modulate      (a * (b + 1)) >> 8                    white leaves the first as it is
    1  modulate 2x   min(255, (a * (b + 1)) >> 7)          half is about "as it is", white is twice as bright
    2  add           min(255, a + b)                       black leaves the first as it is
    3  add signed    a + b - 128, stopped at 0 and 255     half is about "as it is", darker takes away, brighter adds

Then as now: times the pixel's colour, fog, tests, blending. The pixel's alpha is the constant alpha
times the first texture's. "Modulate 2x" is for surfaces brighter than their texture; it is a shift and
a stop at 255. No RGB565 grey is exactly 1 in it: the nearest two are 0.97 and 1.04. Nor is one exactly 0 in
"add signed": the nearest are 5 below and 4 above in red and blue, 3 below and 2 above in green.

The first two were in the design from the start, the other two came at the user's wish, "if thats a small
enough change". It is (estimate): one 9-bit sum a part and a choice, no multiplier more.

### A vertex

Words 11 to 14 are u2 and v2, 32 bits each like u and v. A place in the vertex buffer is 16 words, so
it stays as it is, with word 15 free.

| | Shading | Perspective | A vertex has | Words |
| --- | --- | --- | --- | --- |
| VTX-07 | off | off | x, y, z, u, v, u2, v2 | 11 |
| VTX-08 | on | off | x, y, z, colour, u, v, u2, v2 | 13 |
| VTX-09 | off | on | x, y, z, u, v, 1/w, u2, v2 | 13 |
| VTX-10 | on | on | x, y, z, colour, u, v, 1/w, u2, v2 | 15 |

The index stream does not change. The triangle LOD for the second texture (TEX-36) is made in the FPGA and not sent.

### The parameter list

It grows from 62 words to 74: S2 in 62 to 67, T2 in 68 to 73, six words each like S and T, and in a
list of vertex attributes u2 (or S2) at the three vertices, then v2. They come last, after whichever
of words 54, 60 and 61 ends the list today.

A place's number is 6 bits now and becomes 7, in the register block, primitive assembly and
attribute setup, and `RAST_PARAM` reads as 7 bits. The other way was to let S2 and T2 take the
colours' places, 25 to 42, which keeps 6 bits but rules out a vertex colour with a light map. The
list has to pass 64 words anyway for the vertex alpha that is planned (ATT-06, six more words;
built since: 80 places, of which alpha's six are never sent).

## What changes in the hardware

**Primitive assembly.** Two more values a vertex to copy, or in perspective to multiply by Q: 12
clocks more, or 36.

**Attribute setup.** Two more attributes through the pipeline: 12 clocks more. So in perspective
setup is about 360 clocks where it is about 310 (estimate).

**The engine, before the queue.**

- Two more interpolants of 32 bits, S2 and T2. Q is the same for both textures.
- The walk stays at a pixel for one clock more. `again`, one bit, becomes a count of visits: the
  wall's, or its two with trilinear filtering, and then the light map's.
- S and T, or S2 and T2, are chosen in front of the division, which has a register there and nothing
  before it. The light map's visit has a last level of 0, so the level comes out as 0.
- "Which texture" goes along with the visit and chooses sizes, clamp and filter where they are used.
  The queue is 105 bits wide and becomes 106; its three block RAMs have 108.

**After the queue.** The visit's bit chooses the texture's address (a stage before it is added, into
a register), the texel format in stage 30, and the place's top bit.

**The product.** One stage more, between trilinear's (33) and the colour's (34), which makes 41:

    the wall's (last) visit    its colour and alpha are kept in a register, and the visit ends
    the light map's visit      kept colour times this one, and the pixel goes on

This is trilinear's way of doing it, and it is right for the same reason: visits stay in order
whatever the cache does, so what is kept always belongs to the light map's visit that comes next. A
miss of the light map gives only that visit again. The product takes both numbers from registers, as the sum
does beside it, and "is there a second texture", and which way they are combined, is chosen after them
(`timing-notes.md`). Three multiplier blocks: 35 of 156.

Visits can now end in two stages, before 33 and before the new one. The count of what is on its way has
to take off both. Its limit of 64 still covers the pipeline. (This said that both can happen in one clock.
They cannot: "The engine, built" below.)

| Cost, estimates | |
| --- | --- |
| Block RAMs | none |
| Multiplier blocks | 3 |
| Flip-flops | 192 for the list, 128 for the interpolants, and the new stage |
| A pixel with a light map | one clock more; with trilinear filtering on the wall, three in all |
| A pixel without | nothing in clocks: the new stage is one more to pass |

**The risk is timing.** The last 16 placements were 87.34 to 94.71 MHz for 83.33 wanted. What is
added to paths known to be slow: a choice at the cache's address, and 7-bit places in the register
block. None of it is measured.

## Rules for a program

- **After a light map has changed, flush the cache,** as after any texture. It empties the walls'
  half too: 1,024 clocks, and then a frame's worth of fetches again.
- **Repeat a light map's first texel once before it,** in both directions, where several are packed into
  one texture. The division in perspective can come out a sixteenth of a texel too small, and the filter
  then takes a sixteenth of what is there: of another surface's light map it shows as a faint seam. (Since 2026-12-30 that is
  rare, `hist/2026-12-30-whole-sixteenths.md`; before, it was so on most pixels. The texel costs nothing, so keep it.)
- **A light map's texture is at most 256x256,** as every texture is: 625 parts of 10x10.

## The order of the work

1. **A reference picture, no hardware.** The corridor drawn on the board in two passes with BLD-10.
   Done on 2026-12-21: `sw/host/corridor.py`, below.
2. **The model:** the second texture, the combination, the 74-word list, the split cache in
   `BlockCache` and `CachedRasterModel`; and the library: the second texture, a second `uvs`, `Textures`.
   Done on 2026-12-21, "In the model" below. The benches of today's RTL make the model without it
   (`two_textures=False`); steps 3 to 5 take that away again.
3. **The cache:** the split, with its test. A fetched block must go to the half that the lookup which
   missed looks in. Two textures of the same places in turn must not fetch
   again; a change of mode in the middle must never give a wrong word.
   Done on 2026-12-21, "The cache, built" below: the top bit of the place comes in from outside
   (`lk_top`), and `rasteriser.sv` still gives it the block's own bit.
4. **Setup:** 7-bit places, primitive assembly, attribute setup. The old lists word for word as before.
   Done on 2026-12-21, "The setup, built" below, behind a build parameter that is off until step 5.
5. **The engine,** against the model pixel for pixel and fetch for fetch, with trilinear filtering on
   and off, at the smallest cache too.
   Done on 2026-12-21, "The engine, built" below.
6. **16 seeds, the board,** and the same corridor in one pass beside the picture of step 1.
   Done on 2026-12-22, "On the board" below.

Steps 3 and 4 change nothing that is drawn today, so each can be placed and timed by itself.

## The reference, measured

![The corridor in two passes](../hist/2026-12-21-light-maps-two-passes.png)

`sw/host/corridor.py --compare`, on the board on 2026-12-21; every pixel is the reference model's. 120
triangles a pass, 76,800 pixels, nothing drawn over anything else, a cold texture cache:

| | Clocks | A pixel |
| --- | --- | --- |
| The walls | 148,629 | 1.94 |
| The light maps, multiplying | 279,732 | 3.64 |
| Both passes | 428,361, which is 5.1 ms | 5.58 |
| In one pass with two visits (estimate; measured since: 248,038) | about 247,000, 3.0 ms | 3.2 |

A pixel costs more here than the 1.11 and 2.59 of large triangles because setup and texture fetches are
in it. The estimate is the walls' pass, one clock a pixel more, 48 clocks a triangle more, and the light
maps' 197 fetches.

**Clip to the view.** Clipped at the near plane only, the same picture takes 527,000 and 644,000 clocks,
14.1 ms: walls beside the eye reach far past the screen, and the rasteriser steps over what is beside
the target a clock a pixel (DEF-11).

## In the model

![The corridor in one pass, drawn by the reference model](../hist/2026-12-21-light-maps-one-pass.png)

`sw/host/corridor.py --model --one-pass`. From the library it is two calls more:

    r.texture2(lights)                        # a Texture; combine="modulate2x", "add", "add_signed"; None for none
    r.triangle(a, b, c, uvs=..., uvs2=..., ws=...)

or `draw_batch(..., uvs2=...)`. Triangles without `uvs2` are drawn as ever.
`has_two_textures(link)` says whether the design can do it, and `raster.py check` tries it if so.

- **Against the two passes** no part of a pixel differs by more than one of the picture's steps; 38 % of the
  pixels do by one. The arithmetic allows two, without dithering: the first pass stores the wall in RGB565.
- **Fetches,** a cold first frame: 355 blocks in one pass, the same as the 158 and 197 of the two. That is
  every block once, and says little about the split. A frame after it, with nothing flushed:

  | Fetches in the next frame | Two passes, shared cache | One pass, split cache |
  | --- | --- | --- |
  | as above | 56 | 28, all of the light maps |
  | trilinear filtering on the walls | 102 | 28 |
  | the eye at 400, not at 100 | 40 | 26 |

  The four walls' textures (344 blocks) fit their half. The light maps' texture is 1,024 blocks, twice its
  half, with the parts in use spread over all of it: so some collide. Packed close together, on up to
  512 blocks (256 x 128), they would not. `Textures.crowded` says True for this scene.
- **Clocks** the model does not know. The board has measured them: "On the board" below.

## The cache, built

`rtl/rast/rast_cache.sv` as in "How" above, on the board since 2026-12-21 with the cache still one: nothing
draws two textures yet. No block RAM or multiplier more, five flip-flops. The cache keeps at least 8 blocks
now, not 4: each half needs a place for each of a pixel's four blocks.

32 placements of it, and 32 of the design before it:

| | Meet 83.33 MHz | Worst | Middle | Mean |
| --- | --- | --- | --- | --- |
| Before | 32 of 32 | 83.75 | 91.27 | 91.40 |
| With the split | 30 of 32 | 79.45 | 88.64 | 89.09 |

The mean is 2.3 MHz lower, give or take 0.8, so it is not all luck. It is not the cache either: its own slowest
paths allow 104 to 105 MHz in the middle placement, 1 less than before. What is slow more often is the way from the bus's
address through the choice of the unit to the rasteriser's registers (the place in the parameter list, the
fog table's enable), with no register in between. Why it should be slower now was not found. Step 4 makes
that place a bit wider, so a register on this way belongs in front of it.

## The setup, built

In `rast_regs.sv`, `rast_prim_assembly.sv` and `rast_attr_setup.sv`, as in "The parameter list" and "A vertex"
above. Until the engine was built (step 5) a build parameter, `TWO_TEXTURES`, kept mode bit 13 away; it is gone.

- **Clocks:** 24 more a triangle, 48 in perspective, as estimated.
- **Size:** two flip-flops and about 90 LUTs between on and off, no block RAM. The list's 192 flip-flops are not
  among them: synthesis leaves them out until the engine reads them.
- **A register in front of all units on the bus** came first (`hist/2026-12-21-bus-register.md`). The slow way
  into the register block is gone.

| 16 placements, seeds 1 to 16 | Meet 83.33 MHz | Worst | Middle | Mean |
| --- | --- | --- | --- | --- |
| After step 3 | 15 | 82.84 | 88.64 | 88.98 |
| and the bus register | 15 | 83.07 | 89.61 | 89.33 |
| and this step, switched off | 14 | 78.73 | 91.98 | 90.70 |
| switched on | 15 | 80.46 | 92.88 | 91.78 |

Each mean is good to about 1 MHz: step 4 has cost no speed that shows. What limits the clock now is in the
engine, the filter's last sums (stages 33 and 34) before all; step 5 puts its product right behind them.

## The engine, built

`rtl/rast/rast_engine.sv`, as in "What changes in the hardware", with these differences:

- **The two are combined in two stages,** 34 and 35, not in one: the product and the sum in the first, the
  combine mode's choice and the stop at white in the second. That costs a pixel nothing, and nothing
  follows a multiplication in its own clock.
- **The pixel's colour times the texture's takes two stages too,** 36 and 37, where it took one: see the timing
  below. The pipeline is 43 stages.
- **Never two visits end in one clock.** Behind the first texture's last visit comes the same pixel's visit for the
  second texture, never another first one. The count takes off one, and a simulation stops if that is ever wrong.
- **The settings of the visit's texture** (size, filtering, clamping, address, format) are chosen into
  registers a clock before they are used. The bit that says which texture goes along the division for that.
- **`lk_top` is a register in the engine,** beside the block's number. The rasteriser no longer makes it.
- **"Add signed" subtracts nothing:** the sum's upper two bits say whether 128 less is below 0, in range or above 255.

A pixel costs one clock more with a second texture, with trilinear filtering or without: 5,888 pixels took 7,238
clocks more in simulation, which is one each, 96 for the setup of four triangles, and 78 for each of the
second texture's 16 blocks. `RAST_CAPS` bit 9 says that the design has it.

**Size,** against step 4 switched on: 901 flip-flops (192 of them the list's, 128 the interpolants'), 509 LUTs, 3
multiplier blocks (35 of 156), no block RAM.

| 16 placements, seeds 1 to 16 | Meet 83.33 MHz | Worst | Middle | Mean |
| --- | --- | --- | --- | --- |
| Step 4, switched on | 15 | 80.46 | 92.88 | 91.78 |
| The engine, 42 stages | 14 | 82.48 | 90.72 | 89.54 |
| and the colour's product in two stages, 43 | **16** | 84.54 | 90.34 | 89.84 |

With the engine alone, both failures and the worst path of 5 placements ended in the stage that multiplies the pixel's
colour with the texture's: a sum in front of the multiplier and a choice behind it. Split like the new
stage, it is no longer among the slowest. The mean is about 2 MHz below step 4's, with about 1 MHz of uncertainty in
each: probably real. What limits the clock now is spread out: the blender's `out_data`, the filter's sums (`tex_33`, `tex_32`),
a FIFO of the serial line.

## On the board

2026-12-22, seed 15 (95.15 MHz), in the FPGA's SRAM. The corridor in one pass, `corridor.py --one-pass --compare`: every
pixel is the model's, 248,038 clocks (3.0 ms) where two passes take 431,592 (5.2 ms). The estimate was 247,000.

Two frames after each other with nothing flushed between them:

| Clocks (blocks fetched) | Two passes | One pass |
| --- | --- | --- |
| A first frame, cold cache | 432,707 (355) | 248,644 (355) |
| The next frame | 402,965 (56) | 221,997 (28) |
| trilinear filtering on the walls: first | 509,873 (420) | 328,876 (420) |
| next | 481,241 (102) | 295,628 (28) |
| the eye at 400: first | 392,343 (286) | 225,188 (287) |
| next | 366,253 (40) | 202,305 (26) |

Every number of blocks is the one that the model gave for the scene before there was hardware ("In the model"
above). The second frame shows the split: in two passes the walls and the light maps push each other out.

![The four combine modes on the board](../hist/2026-12-22-two-textures-four-ways.png)

The corridor in all four combine modes, modulate, modulate 2x, add, add signed: every pixel the model's. (The scene is made for
the first. A light map that is added makes nearly everything white.)

## Not in this design

- **A second texture unit** (TEX-33). With the split, each unit would read a half of its own.
- **A mix by the second texture's alpha,** for decals: it needs that alpha kept and about three multipliers more.
  Bit 16 of `RAST_TEX2_SIZE` is free for it. Ways to combine a texture with the pixel's colour are TEX-26.
  (Both designed on 2026-12-22: `vertex-alpha.md`, without a multiplier more.)
- **A flush of one half.** Light maps that change every frame would want it. What it must not miss: a
  light map drawn as an ordinary texture can be in either half.
- **Lit surfaces made once and kept,** which is what Quake 1's own renderer did: the wall's texture
  and the light map drawn into a texture (TGT-08, BLD-10), and that drawn with one texture. It should
  need no hardware; not tried. The fewest bytes a triangle, and best for light that does not change.
