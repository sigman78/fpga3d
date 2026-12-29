# A level of Quake 2, on the reference model

*2026-12-29 · step 1 of a demo to walk through, for measuring speed, lag and what is missing · `sw/host/walk.py`, `gl.py`, `bsp.py`,
`Raster.draw_polygons` · on the model only, not on the board yet*

The user's idea: later, this board as a graphics card for a real game, through a substitute for the library the game draws with. Before that a demo of a
reasonable size: a game's level, drawn live over the FT232H link, with the PC's keyboard. First Quake was meant; its views turned out so small
(470 to 790 triangles at 95%) that the user asked for Quake 2, whose are about twice as large.

## No pictures here

The level is `demo1` of id Software's free Quake 2 demo. Its licence allows private use, and neither showing it in public nor making things from it.
So the program takes the path of a `pak0.pak`, the tests make a level of their own, and no picture is in this repository.

## Three layers

- **`bsp.py` reads the level** into numpy arrays, with the faces sorted once by how they are drawn: kind, texture, light map page. What is seen from where is in the file
  (a table of which clusters see which), so choosing the faces is a lookup and a test which way they are turned.
- **`gl.py` is a small part of OpenGL 1.1**, with its names. GLQuake ran on 3dfx's cards through such a part, so this is where a game could be put on top later. What is not there raises
  `Missing`.
- **`Raster.draw_polygons`** sends many polygons in one call, their words made by numpy.

**A draw call only notes what is to be drawn; `flush()` does the work for the whole frame at once.** A view has 60 to 120 changes of texture, and numpy
costs about the same for ten polygons as for a thousand. The clipping is done for all polygons together too, plane by plane, each with its own number of corners.

## Measured

PC, on this machine, everything but the USB itself (a stand-in for the link that packs the bytes and drops them):

| triangles | draw calls | choose | transform, clip, make words | pack | whole frame | kB |
| --- | --- | --- | --- | --- | --- | --- |
| 951 (the start) | 110 | 0.6 ms | 0.8 ms | 1.9 ms | 3.4 ms | 48 |
| 1,916 | 123 | 0.7 ms | 1.1 ms | 3.1 ms | 4.9 ms | 95 |

So Python is not what limits it, as I had expected it to be. (The model takes 5 to 10 s to draw the picture.)

60 views, from where things and monsters are in the level, in random directions:

| | median | 95% | most |
| --- | --- | --- | --- |
| triangles | 371 | 1,000 | 1,551 |
| pixels walked, in screens of 320x240 | 2.20 | 2.87 | 3.73 |
| texture blocks fetched | 1,666 | 2,644 | 3,025 |
| vertices and indices, kB | 18 | 47 | 74 |
| FPGA, ms (estimate) | 9.7 | 16.3 | 18.3 |
| the same with bilinear filtering | 7.7 | 13.8 | 15.0 |

The estimate: 330 clocks a triangle, 3.3 a pixel (2.34 bilinear) and 85 a block fetched, the last two worked out from the corridor's clocks on the board
(`2026-12-22-two-textures-on-the-board.md`). One of the 60 views takes longer than a sixtieth of a second.

**What I told the user before was too low** (8.4 ms at 95%): it had 2 clocks a pixel and no fetches. A light map and trilinear filtering together take three visits to the texture unit, and a level's
textures do not stay in the cache as the corridor's do. More than half of the pixels walked are of walls behind other walls: they cost as much as those that are seen.
Drawing from near to far does not help that; not drawing them would.

## How it was checked

- **Rays.** In 21 views, and 12 more from just above or below a water surface, 3,072 rays each, the nearest of *all* the level's faces was looked for, whatever the visibility table says, and its distance compared with the depth buffer. No holes. But for
  thin things that a ray misses by less than a pixel, one view was wrong: there the eye was 2.7 units from a wall, nearer than the near plane, where no player can be.
- **The checker was wrong first.** It showed a quarter of the picture as wrong, always because of the same few faces: slivers without area that the level's compiler leaves, which it took for endless planes.
- 31 tests in `sim/cocotb/test_walk.py`: triangles through `gl.py` are the same picture as from `Raster.triangle`, clipping the same as one polygon at a time, a room covers every
  pixel once whichever way the eye looks. 27 deliberate faults: the first round caught 18 and showed eight gaps in the tests; now all but one, which only writes a register once too often.
- The sky's six pictures join without a seam, looked at in eight directions.

## Choices

- **Gamma 1.7.** The game is dark and counted on a brighter monitor. Done to textures and light maps, whose product the picture is, so it is exact and costs nothing a frame; and the
  dark shades get more of the 16-bit colours.
- **Light maps doubled** (`modulate2x`), as the game's are meant.
- Lights that flicker are steady, water stands still, doors stand where they are at the start, and an animated texture shows its first picture.
- Translucent faces are sorted by the distance of their middles, not by the level's tree. Enough for glass; two that cross could be wrong.

## Next

On the board over the FT232H link, flying: then sending counts, and `write_block` still turns every word into a Python number.
