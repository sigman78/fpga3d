# The next triangle is set up while one is drawn

*2026-12-29 · SPD-09, item 4 of `2026-12-29-where-the-time-goes.md` · `rtl/rast/rast_regs.sv`, `rast_engine.sv`, `rast_write_kind.sv`; `sim/replay`, `make replay`*

Setting a triangle up takes 200 to 310 clocks, and half of the triangles of a Quake 2 view have fewer than 32 pixels. Until now one followed the other: set up, draw, set up, draw.

## How

Two things were in the way.

**The engine read the parameter list all the time it drew**, and setup writes the next triangle's words into the same list. Now the engine takes what it needs with `start`: the gradients, the edges' steps, the second short edge, the triangle LOD, about 850 flip-flops. The
start values it had always taken in that clock. After it the list is free. A triangle that is set up before the drawing has ended waits in the list. Two things are not in the list and had to be held in the same way: the second texture's triangle LOD, and
whether the colours have an alpha and are in perspective.

**One `busy` held back every write.** So the next triangle's indices never got in. Now there are three kinds of write:

| Write | Waits until |
| --- | --- |
| a vertex | the vertex buffer has been read for the triangle before it |
| an index, a parameter word, `RAST_PRIM` | the triangle before it is set up and its drawing has begun |
| everything else (the state, `RAST_CTRL`) | everything before it is done |

The third line is what keeps this small. The state cannot change under a triangle, so none of it is kept twice, and a write to `RAST_CTRL` is still the way to wait for everything: no program had to change. The 2D unit and the PC's memory accesses go by the old
`busy`.

## Measuring before placing

A frame's register writes can be kept in a file (`sim/replay/capture.py`) and drawn by the RTL in Verilator, 24 frames in a few seconds: clocks, and a digest of every pixel written, in order. The first version gave frames that were too fast, as the library does not send
again what has not changed: each frame now begins with the state and the vertex pointer as they stood.

| 24 frames of the route, simulated | Before | After |
| --- | --- | --- |
| A frame, mean | 8.87 ms | 7.73 |
| Rasteriser busy, mean | 7.82 | 6.69 |
| The longest frame | 19.8 | 16.5 |
| Digest | 8efab9b6275ec1b1 | the same |

## On the board

Old and new design in turns, default seed, a quiet PC. Both rides along the route were repeated: the FPGA's times were the same within 0.1 ms.

| | Before | After |
| --- | --- | --- |
| 60 places: FPGA busy, median / 95% / most | 6.2 / 12.2 / 14.5 ms | 5.5 / 9.8 / 12.4 |
| 60 places: within one refresh | 93% | 100% |
| Route: FPGA busy, median / 95% / most | 6.9 / 12.6 / 18.5 ms | 6.0 / 10.4 / 14.3 |
| Route: pictures that stood for two refreshes | 2.2% | 1.1% |
| Route: frames a second | 58.8 | 59.3 |
| Route: key to light, median / 95% | 34.9 / 49.8 ms | 34.3 / 44.9 |
| Small triangles as strips, depth only | 245,000 a second | 386,000 |
| The same with colours, texture, perspective, mip levels | 164,000 | 235,000 |

The median hardly matters at 60 pictures a second; the slow places do, and they gain most, since they are the ones with many triangles. The estimate was 1.3 ms a frame.

## Timing

The first version decoded the register's address in the clock of the write, to know its kind. That sits in front of "is this write taken?", which goes everywhere: the slowest path in six of eight placements, 6 of 8 met the clock. `docs/vertex-buffer.md` had said so when it
left this out. The core already decodes which unit a write is for a clock early, beside the bus's register; the kind is now decoded there too, and that path is gone from the table.

Still, 11 of 16 placements meet 83.33 MHz (78.6 to 92.2, middle about 85), where it was 7 of 8. The slow paths are now a different one in each placement, several in units that were not touched. The default seed 1 gives 89.5 MHz.

## What the tests missed at first

All pictures were right from the first run; what failed were clock counts that took setup and drawing to follow each other. New: `overlapped` (random triangles, indexed and lists under one mode, vertices overwritten at once, gaps in the writes) and
`the_next_triangle_is_taken_early` (which write waits for what; a clear is not overtaken; a reset while one waits). Eleven deliberate faults:

- Two got through at first. Colour in perspective changing too early: the library writes the mode between an indexed triangle and a list, so the two never met under one mode. Vertex alpha changing too early: nothing looked at alpha. Both are caught now.
- One is still not caught, and does no harm: a triangle that starts during a flush of the texture cache waits in the pixel queue anyway.

On the board: `raster.py check`, two views the same as the model's in every pixel, and a drawing program killed midway 8 times, the check right after it each time.

## What is left between triangles

The same 24 frames, simulated, 7.7 ms in the mean:

| | ms |
| --- | --- |
| The walk is at a triangle | 5.4 |
| The last pixels on their way out, the next triangle ready | 0.2 |
| The same, the next one not ready | 0.3 |
| Nothing is drawn, a triangle is being set up | 0.8 |
| Nothing is drawn or set up: vertices and state are coming in | 1.1 |

The last two are mostly the changes of state: 75 a frame, and each empties everything. Not waiting for the last pixels, which looked large in `goal-10k-tris.md`, would bring 0.2 ms here. State that travels with its triangle could bring more, up to about 1.5; the early depth
test (1.1 to 1.4 by the older estimate) works on the 5.4.
