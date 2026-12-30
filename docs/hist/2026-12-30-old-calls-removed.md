# The old calls are gone, and the diagrams show today's design

*2026-12-30, item 5 of step 1 in `../draw-calls.md`. On the model and the RTL, and later that night on the board: every pixel as on the model, times in `../draw-calls.md`, "On the board".*

## What changed

- **The Quake level** (`walk.py`) gave its walls as `convex_polygons`. Now they are triangles in one index buffer, made by `mesh.polygons`, with the hint which of them are one flat face, and drawn with `multi_draw_indexed`. Full-screen squares and the sky are strips.
- **`gpu.py`** has the topologies of WebGPU and no others: `triangle_fan`, `quad_list` and `convex_polygons` are gone, and so are indices with a sign or of 8 or 64 bits.
- **`raster.py`** lost `load_vertices`, `draw_indexed`, `alloc_vertices` and `near_plane`. A program that has lists of vertices calls `draw_batch`; `gpu.py` calls `send_batch`. The tests of the vertex buffer itself need to load and draw separately, so the old calls live on for them in `sim/models/vertex_buffer.py`.

## What it did to the picture

Nearly nothing, which was the aim. The general workloads give the same pixels as before. In three views of the level 0.8 to 2.1% of the pixels differ, by two steps at the most. In the heaviest view 12 triangles took the place of 9 others, out of about 4,880: a square drawn as a strip is cut along the other diagonal, and clipped otherwise.
Frames take what they took: 24.5 ms for the heaviest view, 8.7 in the mean.

`fill="lines"` now draws the line between two triangles of one square, where it used to draw the square's outline. That is what graphics interfaces do; who wants an outline draws a line strip.

The demos of `raster.py` have no tests, so they were drawn on the model with the old library and the new one, with the clock faked (they move by the time, and two runs of the same program differ): 0.01% of the pixels differ, by one step. `raster.py check` passes on the model in both formats, and `bench_grid.py` runs.

## Deliberate faults

18 in the new code. The tests caught 9. Seven more were real gaps, now tested: that the faces of one surface, and the pieces of water, are filtered alike; the white square of `--flash`; alpha at the vertices, the range of clamped coordinates and the pause in `draw_batch`; and a strip of lines that starts anew. Two do nothing: one matters only
to a mesh of more than 65,535 vertices, and the other sets a mode bit that is ignored.

## The diagrams were older than thought

They were last touched on 2026-12-21, and `design.md` asks for a new one in the same commit as the change. The picture of the rasteriser had the depth test at the end of the pipeline (it is the first thing since 2026-12-29), and knew no vertex buffer, setup, second texture or colour in perspective. The system picture had no FT232H link. Now a triangle's way is in three pictures: from a draw call to a batch
(`draw-calls`), from there to the parameter list (`setup`), and from that to the memory (`raster`). `system`, `memory`, `clocks` and `alpha` are corrected.

## For a write-up

A diagram has no test. The feature table in `graphics-api.md` has one, which compares it with the code, and it failed today when a line changed, as it should. The diagrams went wrong one change after the other for nine days, and nothing said so.
