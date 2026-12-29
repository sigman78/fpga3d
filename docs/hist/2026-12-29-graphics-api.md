# An interface that can say more than the FPGA can do

*2026-12-29 · `sw/host/gpu.py`, `gpu_pass.py`, in the place of `gl.py` · described in `docs/graphics-api.md` · every picture compared is the same as before, on the model and on the board*

The user's wish: an interface roughly like a real one with some modern twists (upload textures and static resources, configure pipelines, submit primitives with indices or without), "designed
opportunistically so we could cover even not supported cases".

## What came of "not supported"

The first layer raised an error for what the FPGA has not. That finds the first missing thing in a game, and then the game stops. Now everything that a library of this class can say can be said, and
gets one of four answers: the FPGA does it, the PC does it, it is drawn in the nearest way, or it is missing. The device counts the last two, by primitives.
So a real game's first run is a list of what the FPGA should learn next, with how much each thing matters.

Of 44 features 13 are native and 12 are done by the PC with the picture as asked for: lines and points of any size, polygons as lines, flat shading, depth bias, meshes with more than 256 vertices, vertex
programs. 9 are approximate, 10 missing.

**Blending has no table of what is supported.** Each blend asked for and each of the FPGA's modes are worked out for the same 216 values and compared. That found some that nobody had listed: `one, one`, for lights, is
exactly the additive mode with the alphas left out (two bits of `RAST_COMBINE`, made for decals), and everything with the picture's own alpha is exact, since the picture has none.

## What it cost

Nothing that shows: 56 frames a second against 54 to 58 with the old layer, in turn on the same 40 places. **At first it was 3 ms a frame slower**, with the FPGA no busier. The layer set
"colour in perspective" once a pass, and the library asked the board each time whether it has that. The answer comes only when all the drawing before it is done, here the clearing, which was meant to go on
while the PC works. The library asks once now, and a test fails if a pass reads anything.

## Checks

- Three views of the level: the pictures of the old layer, bit for bit. On the board, three views: the model's in every pixel.
- `test_gpu.py`: every blend called exact is drawn by the model and held against the formula; strips, fans, restart and base vertices against single triangles; lines, points and depth bias against
  counted pixels; every value of every setting makes a pipeline that can be drawn with. `test_walk.py` keeps the level.
- Deliberate faults: the first count, 41 of 41 caught, was worth nothing: one test was failing without any fault. Repeated from a clean start: 31. Nine gaps in the tests closed; the last one makes no difference to
  a picture (the sky, a million units away, moved by a few).

## Not done

See the end of `docs/graphics-api.md`. First among them: shared vertices are sent once for each triangle, which will matter for monsters.
