# Triangle setup for two textures

*2026-12-21, on `main`. Step 4 of `docs/light-maps.md`.*

## What was built

A light map needs a second pair of texture coordinates at each vertex. Now the setup has them: a vertex in the
vertex buffer can have words 11 to 14, the parameter list 12 words more (62 to 73), primitive assembly copies
the two values or multiplies them by Q, and attribute setup makes their gradients. The engine does not look at
them yet, so nothing is drawn with them.

Primitive assembly had "u, then v" as one bit. It is a count to two or to four now, and everything that looked
one value ahead asks "what comes next". Attribute setup has two more attributes in its order, at the end. A
place in the list has 7 bits everywhere, not 6.

## A switch

The register block would have taken the new mode bit while the engine cannot draw it. So there is a build
parameter, `TWO_TEXTURES`, which is off: mode bit 13 is not kept and reads 0, as before. A bench turns it on,
and so did one round of placements. `RAST_CAPS` does not claim two textures either way. Step 5 turns it on for
good.

## The bench

The two modules have benches of their own, which got a fifth mode bit. But those benches write the list
themselves. A place left at 6 bits in the register block would have passed both: the words meant for 64 and up
would land on 0 and up, on top of the edges.

So the rasteriser's bench has a new test. It sends lists and indexed triangles in every mode, with the mode
changing within some, and after each triangle compares all 74 places with the model's. The model keeps a
list in the same way as the hardware, words of the triangle before included, so a word in a wrong place shows
even where the mode has no use for that place. The scissor rectangle is empty, since what the engine would draw is
wrong for now.

17 deliberate faults, nine in the register block and four in each module: all noticed.

## What it costs

| | |
| --- | --- |
| Clocks a triangle, no perspective | 24 more |
| in perspective | 48 more |
| Flip-flops, LUTs: switch on against off | 2 and about 90 |
| Block RAMs, multipliers | none |

The clocks are what the design had estimated. The 192 flip-flops of the longer list are not in the count:
nothing reads them yet, so synthesis leaves them out. They come with step 5.

Attribute setup reads a copy of the list, 64 words in LUTs. With 128, Yosys moved it into a block RAM without
a word. Only a count of the cells showed it. An attribute in the source keeps it in LUTs.

| 16 placements, the same seeds | Meet 83.33 MHz | Worst | Middle | Mean |
| --- | --- | --- | --- | --- |
| before, with the bus register | 15 | 83.07 | 89.61 | 89.33 |
| setup for two, switched off (as committed) | 14 | 78.73 | 91.98 | 90.70 |
| switched on | 15 | 80.46 | 92.88 | 91.78 |

Each mean is good to about 1 MHz, so the setup has not made the design slower, and that it looks faster is
most likely luck. The three placements that miss in the lower two rows end in the blending's registers and the
filter's last sum, which this step does not touch.

## Checks

- Lint, video simulation and proofs pass; no proof reads what changed.
- The whole test suite. The rasteriser's bench runs once more with the switch on, with one texture: all as before.
- On the board (SRAM, seed 7, 90.24 MHz): `raster.py check` in four formats, seed 921; the 2D accelerator's
  check; the memory's self-test; the corridor in two passes with and without trilinear filtering. Every pixel
  the model's.

## Angles for a write-up

- Two modules right by themselves, and the wire between them a bit too narrow: what only a test of the whole sees.
- A capability bit is a promise. Half a feature stays behind a switch.
- Count the cells after every change, also when nothing should have changed.
