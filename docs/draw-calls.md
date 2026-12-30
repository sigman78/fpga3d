# Draw calls and meshlets: design

*2026-12-30. A design; nothing is built. Step 1 of three: (1) this, on the PC only; (2) the formats `pc_setup` and `unindexed`
leave the FPGA; (3) triangle setup in two stages. The direction is the user's: an explicit interface that looks modern, with
triangle lists, triangle strips and indexed meshes, which the library turns into what the FPGA draws; the old calls go at once; and
Quake 2 is one sample workload, not what the design is fitted to. The rest are my choices, each with its reason.*

*Items of `gpu-spec.md`: GEO-02, GEO-04, GEO-07, GEO-09. Not in this step: GEO-08, SHD-04, GEO-21.*

## In short

- `draw_indexed` in `sw/host/gpu.py` looks its indices up and sends **every triangle with three vertices of its own**. After this step a
  vertex goes to the FPGA once for each batch that uses it.
- A mesh may have any size. The library cuts it into **meshlets** of at most 256 different vertices, which is what the vertex buffer holds.
  A program never sees that number.
- Fans, quads and polygons are no longer topologies. A helper turns them into indices when a mesh is loaded.
- The FPGA does not change.

## The interface

| Call | Draws |
| --- | --- |
| `draw(first, count)` | vertices in a row |
| `draw_indexed(first, count, base_vertex=0)` | vertices by index |
| `multi_draw(firsts, counts, groups=None)` | many of the first in one call |
| `multi_draw_indexed(firsts, counts, base_vertices=0, groups=None)` | many of the second; new |

- **Topologies:** `triangle_list`, `triangle_strip`, `line_list`, `line_strip`, `point_list`: those of WebGPU. `triangle_fan`, `quad_list` and `convex_polygons` go.
- **Index buffers** are 16 or 32 bits without sign. The highest number starts a strip anew. Other types are refused.
- **One draw is one surface** for `Sampler(mip="auto")` and for anisotropy: all its triangles get the same filter and LOD bias. Until now each
  triangle chose for itself, which can break a mesh into runs with different state. `groups` stays, for draws that are parts of one flat surface.

A new file, `sw/host/mesh.py`, has what is done once, when a mesh is loaded:

| Function | |
| --- | --- |
| `polygons(counts)` | indices for convex polygons, quads and fans |
| `weld(vertices)` | equal vertices become one: vertices and indices |
| `optimize(indices)` | another order of the triangles, so that meshlets come out round and share more |

`optimize` is a call of its own, because the order of triangles is visible with blending: only the program knows whether it is free. The library itself never reorders within a mesh.

**Nothing is compared while drawing.** Which vertices are shared is what the program says: by its indices, or by the order of a strip. A `triangle_list` drawn with `draw` shares nothing and goes out as it is, even if some
of its vertices are equal; a program that wants them shared calls `weld` once, when it loads the mesh.

## From a draw call to batches

A **meshlet** is a run of a draw's triangles with at most 256 different vertices. A **batch** is one load of the vertex buffer and the indices that draw from it.

1. **Cut**, once. At the first draw of a range of an index buffer, its triangles are gathered in their order until the next one would bring in a 257th
   vertex. The result is kept with the index buffer, for that range and topology, until the buffer is written. (Not when the buffer is made: the ranges are not known then.)
2. **Vertex stage**, once for each vertex and not for each corner of a triangle.
3. **Cull and clip** triangles. What is wholly in view and faces the eye stays indexed.
4. **Drop** the vertices that no triangle uses any more, and number the others from 0.
5. **Pack**: meshlets that follow each other with the same state share a batch as long as they fit.
6. **Send** the vertices, then the indices.

For each batch there is one scale of 1/w (2**31 at its nearest vertex) and one shift of u and v, by whole textures. Today both are chosen for each
triangle, and that alone is why equal vertices are sent with different bits. The FPGA needs neither: primitive assembly scales each triangle's 1/w itself (`vertex-buffer.md`).

**Strips.** What is left of a strip after culling is runs of neighbouring triangles, and each run is sent as a strip. It does not matter whether a run begins with an odd
triangle, because the PC has culled already and the FPGA's culling is off.

**Loose triangles.** Some cannot share, and are sent as today, as small fans:

| | Why |
| --- | --- |
| Triangles cut at the edge of the view | they have new vertices |
| Lines and points | made into rectangles for each frame |
| Flat shading, depth bias by slope | the vertex has a value of its own for each triangle |
| A batch whose u or v goes beyond 2,048 texels either way after the shift, or whose farthest vertex is over 4,096 times as far as its nearest | the limits of the vertex format's precision |

So fans stay in the FPGA, and only the library uses them.

## Below: `raster.py`

`send_batch(rows, indices, topology)` takes the place of `draw_polygons`, `load_vertices`, `alloc_vertices` and `draw_indexed` there. Topology is list, strip or
fan, with restart. The demos in `raster.py`, `check()`, `scripts/bench_grid.py` and the tests that use the old calls are ported. `triangle()` and `send_as()` stay until step 2, because the tests of the two old formats go through them.

## What was measured for this

With a scratch copy of the library, not the code to come.

**How meshes cut**, with vertices of 22 bytes and indices of 2. Without sharing a triangle is 72 bytes.

| Mesh | Vertices a triangle, at best | 256, order as given | 256, optimized | 512, optimized |
| --- | --- | --- | --- | --- |
| Terrain, 64 x 64 cells, row by row | 0.52 | 0.68 (21 bytes) | 0.58 (19 bytes) | 0.58 |
| The same in random order | 0.52 | 2.92 (70 bytes) | 0.59 (19 bytes) | 0.56 |
| 400 boxes with sharp edges | 2.00 | 2.00 (50 bytes) | not tried | not tried |
| All models of the Quake 2 demo | 0.84 | 0.89 | 0.85 | not tried |

A row of a terrain 256 cells wide does not fit a meshlet: 1.01 as given, so `optimize` matters most there. A vertex buffer of 512 would bring next to nothing on these meshes: it stays at 256.
Optimizing took 0.1 to 0.3 s for 8,192 triangles, which is for loading and not for a frame.

**Frames of the Quake 2 level** on the RTL, with the link at its measured speed. The heaviest view, and the mean of 24 along the route:

| | Vertices, kB | Frame, ms | Frame with setup in two stages (step 3), ms |
| --- | --- | --- | --- |
| Today | 266 / 64.8 | 27.5 / 9.9 | 25.4 / 9.1 |
| Shared vertices, walls still polygons | 186 / 46.0 | 25.3 / 9.4 | 21.4 / 8.5 |
| **Shared vertices, walls as triangles: this design** | 191 / 49.5 | 25.8 / 9.8 | 21.7 / 8.8 |
| The same, clipped only where the guard band ends | 189 / 47.9 | 33.0 / 12.0 | 28.8 / 11.1 |

- **Sharing and two-stage setup need each other.** Alone they save 2.2 and 2.1 ms of the heaviest view, together 6.1.
- **Polygons as triangles cost** 0.3 to 0.5 ms: a wall at the edge of the view is cut triangle by triangle, 7% more triangles on the route. I take that for an interface without a topology that no
  graphics library has any more.
- **Clipping stays at the edge of the view.** Leaving it to the guard band would let more triangles share, but the FPGA walks the pixels outside, 7 ms of them in the heaviest view.

## Workloads

`sw/host/workloads.py`, beside the Quake frames, so that no choice rests on one game:

| Workload | What it is for |
| --- | --- |
| Terrain with a repeating texture | large mesh, the range of u and v, near and far in one draw |
| Smooth closed mesh of several thousand vertices | culling within meshlets |
| Many small separate objects | packing, state changes |
| A mesh in random order | the worst case, with and without `optimize` |

Each says: triangles, vertices and bytes a triangle, batches, the PC's time, and clocks on the RTL. `sim/replay/capture.py` learns to take them.

`sim/replay/replay.cpp` gets the real `host_bridge` in front of the rasteriser. It has a simple stand-in now that is slower than the link: it says 30.8 ms for the heaviest view where the real bridge gives 27.5, and the same whether the link is fast or slow.

## How it is checked

- The board and the model agree in every pixel, as ever.
- Old against new on the 32 frames: **not bit for bit the same**, since 1/w and the texture coordinates are rounded otherwise. The depth and the edges of triangles that are not cut stay exactly the same; how many pixels change and by how much is measured and written down before the old code goes.
- Cutting: every triangle once, in its order, never over 256 vertices; for random meshes and all the workloads.
- Each limit in the table of loose triangles has a test on either side of it.
- Deliberate faults, as for the other modules.
- Goals: at most 25.8 and 9.8 ms in the table above, and no more of the PC's time than today (10.0 ms to prepare the heaviest view, 2.8 in the mean). The last is not certain: the scratch copy took 13.4 and 3.6, because walls as triangles have more corners to clip, cull and turn into words. Sending has to be watched as well (10.5 and 3.2 ms today, without the link): the scratch copy took 25 and 8.3, since it found equal vertices by comparing whole rows. The design knows them by their index, which is far cheaper; the workloads report preparing and sending apart.

## The order of the work

1. Workloads and the real bridge in the replay; today's numbers for all of them.
2. `mesh.py` with its tests.
3. `send_batch` in `raster.py`.
4. The new path in `gpu.py` and `gpu_pass.py`; compare old and new.
5. Port `walk.py`, the demos and the tests; remove the old calls and topologies.
6. On the board; `graphics-api.md`, `command-stream.md`, `vertex-buffer.md`, `glossary.md` and the checklist brought up to date.

## Later, and what this prepares

- **Drawing a run of vertices without indices** (GEO-08) needs a small command in the FPGA. Until then a plain list or strip has an index for each vertex, 2 bytes beside 22.
- **Transform in the FPGA** (GEO-21, "No, decided" today) would keep the meshlets of step 1 in the SDRAM and send only a matrix. That is a decision of its own.
- **Stated vertex formats** (SHD-04) are parked.
