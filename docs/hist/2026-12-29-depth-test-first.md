# The depth test comes before the texture

*2026-12-29 · SPD-13, item 3 of `2026-12-29-where-the-time-goes.md` · `rtl/rast/rast_engine.sv`, `sim/models/raster_model.py`*

The depth test was the last thing that happened to a pixel. By then it had been to the texture for its colour, up to four times (two textures, two mip levels each), and had perhaps had a block of 64 words fetched. In the Quake 2 level about a quarter of the pixels are behind something that is already drawn.

## How

**Read early, write late.** A depth test in front of the texture usually brings a question with it: may the depth be written there too? Not if the alpha test can still drop the pixel. Here the question does not come up. A triangle starts when the one before it is in the memory
altogether, so no two pixels of one place are ever in the engine together, and what is read early is still right when the new depth is written at the end. So only the reading moved.

**The walk is a stage of its own now.** Before, the walk along a row stood still while a pixel made its visits to the textures. Now:

    walk -> depth test (5 clocks) -> FIFO of 16 pixels -> visits -> the pipeline as it was

The walk goes on at a pixel a clock. What passes the test waits in the FIFO with its interpolants, 328 bits, and makes its visits from there. A hidden pixel costs one clock, and often none: the pixels in front of it take two or three each, and the walk passes over hidden ones meanwhile.
The same goes for the four or five clocks at the start of every row.

The end of the pipeline is two stages shorter, as nothing waits for the depth there. The way to the first pixel is seven clocks longer.

**What a program can see:** `RAST_TEX_FETCHES` and the counter of fetched blocks count less, as hidden pixels fetch nothing. Pixels are counted before the test, as before.

## What it brought

In simulation, 24 frames of the route (`make replay`), with the same digest of all pixels written:

| | Before | After |
| --- | --- | --- |
| A frame, mean | 7.73 ms | 6.93 |
| Rasteriser busy, mean | 6.69 | 5.90 |
| The longest frame | 16.5 | 14.8 |

A hidden pixel with four visits: 1.1 to 1.2 clocks with everything around it, where a visible one takes 4.8.

On the board, old and new design in turns, twice each, default seed:

| | Before | After |
| --- | --- | --- |
| 60 places: FPGA busy, median / 95% / most | 5.5 / 9.8 / 12.4 ms | 4.8 / 8.1 / 10.8 |
| 60 places: blocks of texture fetched, median | 794 | 482 |
| Route: FPGA busy, median / 95% / most | 6.0 / 10.3 / 14.4 ms | 5.2 / 9.0 / 12.6 |
| Route: key to light, 95% | 50.5 and 50.3 ms | 46.8 and 47.2 |
| Route: pictures that stood for two refreshes | 2.2 and 2.7% | 2.0 and 2.2% |
| Small triangles, depth only | 385,000 a second | the same |

The FPGA's times repeat within 0.1 ms. The last two lines about the route are to be compared with each other only, not with the entry before this one: the PC had other work this time (a remote desktop), and its own part of a frame took 3.0 to 3.5 ms in the middle instead of 2.3. That is probably why the
pictures that miss a refresh hardly became fewer (not looked into). In the 60 places 98 and 94% of the frames were within a refresh, before the change 99 and 99, probably for the same reason.

The estimate was 1.1 ms a frame.

## Tried and left

- **A larger FIFO**, 32 or 64 pixels: 0.01 ms.
- **Near walls first.** With the groups of walls drawn from near to far 8% fewer pixels are written, but a frame gains only 0.18 ms, before what the sorting costs the PC. The order by texture stays.

## Timing

The FIFO's read address depends on whether this is the pixel's last visit, and that on bits of the mode, which come from the other end of the rasteriser: the slowest path in two of the first eight placements. They do not change while something is drawn, so copies next to the
FIFO do. The same was then true of attribute setup, where the same bits were in the way of three placements out of eight; it has copies of its own now, which synthesis is told to keep apart.

After that 14 of 16 placements meet 83.33 MHz (78.2 to 90.6, middle about 86), where it was 11 of 16. The default seed 1 gives 85.7 MHz. The change takes 164 of the small LUT memories and about 600 flip-flops, and no block RAM.

## Tests

The model asks for texels only after the depth test, so every test that compares the fetches also checks that hidden pixels cause none. New is `hidden_pixels`: what they may cost, said in the test and not asked of the model; hidden and visible pixels in turns; and a square that the alpha test
drops, which must leave the depth as it was. The engine's check for two pixels of one place looked at the last four stages; it now keeps a list of the places that are on their way, from the read to two clocks after the write.

Ten deliberate faults were all caught. Four tests had to change because they relied on hidden pixels fetching something. Two of them demand that the cache was busy enough: there the test draws more that is visible, and the demand stayed.

## What this makes harder

Letting the next triangle in before the last one is in the memory, which `goal-10k-tris.md` wants for small triangles. Four clocks lay between reading and writing a depth; now it is about 50, and in that time pixels of another triangle must not ask for the same place. In this level that wait is
0.2 to 0.5 ms a frame.
