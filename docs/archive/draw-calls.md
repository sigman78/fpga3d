# Draw calls and meshlets: design

*2026-12-30. The design is settled, and all three steps of it are built (see "The plan"). The direction is the user's: an explicit interface that looks modern, with
triangle lists, triangle strips and indexed meshes, which the library turns into what the FPGA draws; the old calls go at once; 1/w without a "nearest vertex"; and
Quake 2 is one sample workload, not what the design is fitted to. The rest are my choices, each with its reason, agreed by the user on the same day.*

*Items of `gpu-spec.md`: GEO-02, GEO-04, GEO-05, GEO-07, GEO-09, SPD-14. Not in this plan: GEO-08, SHD-04, GEO-21.*

## The plan

| Step | What | Where | Done when |
| --- | --- | --- | --- |
| **1. Draw calls** (done 2026-12-30) | the interface below, meshlets, shared vertices, 1/w as a value of the vertex, faces | PC only | the goals under "How it is checked"; old calls and topologies gone |
| **2. Old formats out** (done 2026-12-30) | `pc_setup`, `unindexed` and `RAST_PARAM` go; 1/w becomes a 32-bit float; the registers' version goes up | FPGA, model, library | the tests catch setup faults without `pc_setup` to compare with; 83.33 MHz in as many placements as before |
| **3. Setup in two stages** (done 2026-12-30) | one triangle's vertices are assembled while the one before it goes through edge and attribute setup | FPGA | about 21.4 and 8.5 ms in the table of frames below; the clock as before |

Each step is on the board before the next begins. Step 1 has an order of its own, at the end.

## What is decided

| Question | Decision |
| --- | --- |
| Topologies | triangle lists and strips, line lists and strips, points. No fans, quads, polygons |
| Where polygons become triangles | behind the clipping, in the library, by a hint in the index buffer (faces) |
| What is shared | what the indices or the strip say. Nothing is compared while drawing; `weld` is for loading |
| Order of triangles | never changed by the library. `optimize` is for loading |
| Indices | 16 or 32 bits for the program. In the FPGA a word of 16 bits as now, 8 in use; no packing into 8 |
| Vertex buffer | stays at 256 vertices |
| 1/w | the vertex's own; 20 significant bits in step 1, a 32-bit float since step 2 |
| Filter | one for a draw, or for a group of draws |
| Clipping | at the edge of the view, on the PC. Not left to the guard band |
| Fans in the FPGA | stay, for the library's own use |
| Setup | two stages, not three: two thirds of the gain, without a second hand-over between edges and attributes |
| Compact vertices, transform in the FPGA | not now, each a decision of its own |
| Workloads | general ones beside the Quake frames; every number says which it is from |

## In short

- `draw_indexed` in `sw/host/gpu.py` looks its indices up and sends **every triangle with three vertices of its own**. After this step a
  vertex goes to the FPGA once for each batch that uses it.
- A mesh may have any size. The library cuts it into **meshlets** of at most 256 different vertices, which is what the vertex buffer holds.
  A program never sees that number.
- Fans, quads and polygons are no longer topologies. A helper turns them into indices when a mesh is loaded.
- The FPGA does not change in this step.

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
| `polygons(counts)` | indices for convex polygons, quads and fans, and which triangles make one **face** (below) |
| `weld(vertices)` | equal vertices become one: vertices and indices |
| `optimize(indices)` | another order of the triangles, so that meshlets come out round and share more |

`optimize` is a call of its own, because the order of triangles is visible with blending: only the program knows whether it is free. The library itself never reorders within a mesh.

**Nothing is compared while drawing.** Which vertices are shared is what the program says: by its indices, or by the order of a strip. A `triangle_list` drawn with `draw` shares nothing and goes out as it is, even if some
of its vertices are equal; a program that wants them shared calls `weld` once, when it loads the mesh.

## Faces: where polygons become triangles

A program that has polygons gives triangles, as everywhere. But an index buffer may say which of its triangles in a row are one flat convex face: `create_buffer(indices, faces=counts)`, which `polygons` fills in. It is a hint: the draw
calls are the same, the picture is the same, and without it everything works.

The library then culls and clips a face once, not triangle by triangle, and sends it as a fan. So the border between polygons and triangles is behind the clipping, inside the library, and not in the interface. The program answers for a face being flat, also
after its vertex stage. A draw that begins or ends within a face has that one as separate triangles, and `optimize` keeps faces whole. Once clipping is in the FPGA the hint can be ignored.

## 1/w

Today the number sent is 2**31 * near / w, where near is the nearest vertex **of the triangle**. The first draft of this design took the nearest of the batch. Both make a vertex's number depend on its neighbours, and with a batch even on what was culled, so
the last bits of a wall could change because a monster moved. Instead:

- **The value is 1/w, rounded to 20 significant bits.** Nothing else goes into it: a floating point number.
- **In this step** it is put into the 32-bit word of today with a shift that is the same for a batch, a power of two. The FPGA shifts each triangle's three left as far as they go anyway, so the shift falls out again exactly (for vertices up to 2,048 times as far
  as the batch's nearest; beyond that the last bits go).
- **Since step 2** the word is a 32-bit float, in any unit, and no shift is left on the PC. (The FPGA takes all 24 bits of the mantissa. The library still rounds to the 20 that were decided on: more changes nothing that can be seen, and so every picture is the one of step 1.) Primitive assembly takes the largest exponent of the three and moves the other two mantissas by the difference, a bit a clock, instead of moving all three until the first 1 is at the top.
  That costs nothing to speak of: 30,658 LUTs in the whole design where it had 30,644. The vertex stays as large as it was.

| Significant bits of 1/w | 24 | 20 | 16 | 14 | 12 | 10 |
| --- | --- | --- | --- | --- | --- | --- |
| Worst error in texels: wall, 512 texels, depth 1:8 | 0.0000 | 0.0002 | 0.003 | 0.012 | 0.05 | 0.18 |
| Worst error in texels: floor, 4,096 texels, depth 1:1000 | 0.0001 | 0.001 | 0.024 | 0.09 | 0.36 | 1.4 |
| Pixels unlike those with 24 bits, 8 frames on the model | | 0.03% | 0.25% | 0.9% | 3.0% | not compared |

A texel is divided into sixteenths, and the division for a pixel keeps 16 bits of 1/w (`rast_persp.sv`), so 16 bits would do and 20 are plenty. With one shift for a whole frame 0.001% of the pixels changed, by one step of colour. Against today's pictures
about 10% of the pixels change, nearly all by one step of 32 and none by more than 3: the scale is another one.

## From a draw call to batches

![From a draw call to the FPGA](../diagrams/draw-calls.svg)

A **meshlet** is a run of a draw's triangles with at most 256 different vertices. A **batch** is one load of the vertex buffer and the indices that draw from it.

1. **Cut**, once. At the first draw of a range of an index buffer, its triangles are gathered in their order until the next one would bring in a 257th
   vertex. The result is kept with the index buffer, for that range and topology, until the buffer is written. (Not when the buffer is made: the ranges are not known then.)
2. **Vertex stage**, once for each vertex and not for each corner of a triangle.
3. **Cull and clip** triangles, or whole faces. What is wholly in view and faces the eye stays indexed.
4. **Drop** the vertices that no triangle uses any more, and number the others from 0.
5. **Pack**: meshlets that follow each other with the same state share a batch as long as they fit.
6. **Send** the vertices, then the indices.

**What is sent for a vertex depends on that vertex alone**, not on the triangle it is in or on what else is in view: see "1/w" below. u and v are moved by whole textures only where a meshlet needs it to stay within
2,048 texels, and the same for all its vertices, seen or not.

**Strips.** What is left of a strip after culling is runs of neighbouring triangles, and each run is sent as a strip. It does not matter whether a run begins with an odd
triangle, because the PC has culled already and the FPGA's culling is off.

**Loose triangles.** Some cannot share, and are sent as today, as small fans:

| | Why |
| --- | --- |
| Triangles and faces cut at the edge of the view | they have new vertices |
| Lines and points | made into rectangles for each frame |
| Flat shading, depth bias by slope | the vertex has a value of its own for each triangle |
| A meshlet whose u or v goes beyond 2,048 texels either way even after the shift | the range of the vertex format |

So fans stay in the FPGA, and only the library uses them.

## Below: `raster.py`

`send_batch(rows, indices, topology)` takes the place of `draw_polygons`, `load_vertices`, `alloc_vertices` and `draw_indexed` there. Topology is list, strip or
fan, with restart. The demos in `raster.py`, `check()`, `scripts/bench_grid.py` and the tests that use the old calls are ported. `triangle()` and `send_as()` stayed until step 2, because the tests of the two old formats went through them.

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

**Frames of the Quake 2 level** on the RTL, with the real bridge and the link at its measured speed. The heaviest view, and the mean of 24 along the route:

| | Vertices, kB | Frame, ms | Frame with setup in two stages (step 3), ms |
| --- | --- | --- | --- |
| Today | 266 / 64.8 | 27.5 / 9.9 | 25.4 / 9.1 |
| **Shared vertices, walls clipped as faces: this design** | 186 / 46.0 | 25.3 / 9.4 | 21.4 / 8.5 |
| The same without faces, each triangle clipped by itself | 191 / 49.5 | 25.8 / 9.8 | 21.7 / 8.8 |
| That, clipped only where the guard band ends | 189 / 47.9 | 33.0 / 12.0 | 28.8 / 11.1 |

- **Sharing and two-stage setup need each other.** Alone they save 2.2 and 2.1 ms of the heaviest view, together 6.1.
- **Faces are worth having:** without them a wall at the edge of the view is cut triangle by triangle, 7% more triangles on the route and 0.3 to 0.5 ms.
- **Clipping stays at the edge of the view.** Leaving it to the guard band would let more triangles share, but the FPGA walks the pixels outside, 7 ms of them in the heaviest view.

## As built: what sharing brings (order of work, 2 to 4)

The new path is in, for all draw calls; and since item 5 `walk.py` gives its walls as indexed faces (the Quake rows are from before that; after it 8.7 and 24.5 ms). The same frames as in the table under "Workloads", on the RTL with the real bridge; the last three columns
with scratch versions of what could come next:

| | Vertices a triangle | Batches | Bytes a triangle | Prepare, ms | Send, ms | Frame, ms | before | Two-stage setup | Faster bridge | Both |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| terrain | 1.14 | 11 | 31.0 | 4.6 | 1.2 | 11.1 | 14.0 | 8.6 | 10.0 | 7.6 |
| shuffled | 2.91 | 27 | 70.0 | 12.0 | 2.7 | 13.9 | 13.9 | | | |
| optimized: that after `mesh.optimize` | 0.93 | 9 | 26.4 | 2.9 | 1.0 | 10.8 | | 8.3 | 9.9 | 7.5 |
| knot | 0.66 | 14 | 15.3 | 2.8 | 1.3 | 19.1 | 24.3 | 14.6 | 17.8 | 13.7 |
| strips | 0.66 | 14 | 11.6 | 3.1 | 1.1 | 18.5 | 24.3 | 14.6 | 17.6 | 13.7 |
| boxes | 2.03 | 20 | 50.7 | 6.2 | 1.7 | 11.5 | 12.0 | 9.2 | 9.8 | 8.8 |
| quake, 24 frames on the route | 1.44 | 80 | 41.7 | 2.6 | 1.7 | 8.8 | 9.4 | 8.0 | 8.0 | 7.3 |
| quake, the heaviest frame | 1.43 | 251 | 40.3 | 7.0 | 6.0 | 24.6 | 27.5 | 20.8 | 21.4 | 17.9 |

- **The goals are met:** 24.6 and 8.8 ms where 25.3 and 9.4 were asked for, and the PC takes less time than before, but for `shuffled`, which takes a third more to prepare.
- **Vertices a triangle are counted after culling and clipping.** Before, terrain has 0.82 as given and 0.58 optimized, the knot 0.55 and 0.56. In view, half of a meshlet may be gone, and each triangle cut at the edge has vertices of its own, three or more: on the terrain 209 of 2,276.
- **Setup in two stages is worth more than the design said**, and to the general workloads most: 2.3 to 4.5 ms of a frame, 23% of terrain and knot.
- **Old against new, 16 frames on the model:** the same triangles with the same positions, depths and colours in all words, also those that were cut (looked at in one frame each of terrain, knot, boxes and Quake; for boxes but for the colours, see below). 9 to 14% of the pixels differ with a texture, none by more than 3 steps, and 0.02% without one.

What the design left open, or what came out another way:

- **Packing cuts a second time.** Meshlets are cut once and kept; what is left of them in a frame is packed into batches by the same function (`gpu_pass.pack`), polygon by polygon. So a batch may begin within a meshlet, and two halves of meshlets share one.
- **Everything but strips is a fan that begins with a restart**, single triangles too: three indices as in a list, and faces, cut triangles and whole ones need no change of topology between them.
- **In a strip a cut triangle goes to and fro** between its two sides, as a strip of its own, so that nothing changes there either. It is divided along another diagonal than in a list: a few pixels differ by one step.
- **One colour for a whole draw goes into a register, and that is now decided by all its vertices**, seen or not. Before, it was by those in view, and the pixels of a box changed by a step when its last other-coloured side turned away.
- **Draw calls that are one state to the FPGA share a batch**, whatever their transforms: 20 batches for 400 boxes instead of 361.
- **Vertices that a clipped triangle keeps are sent again.** They could be shared with its neighbours. Not tried, and not counted.

## As built: setup in two stages (step 3)

While edge setup and attribute setup work on one triangle, primitive assembly already makes the words of the next. The same frames as above on the RTL, the pictures the same in every pixel:

| Frame, ms | terrain | shuffled | optimized | knot | strips | boxes | quake, 24 frames | quake, the heaviest |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| step 2 | 11.1 | 13.8 | 10.8 | 19.0 | 18.4 | 11.5 | 8.7 | 24.5 |
| **step 3** | **8.5** | **13.0** | **8.2** | **14.4** | **14.4** | **9.1** | **7.9** | **20.6** |

- **A small triangle costs what the slower stage takes,** which is the second but where most triangles are culled: 143 clocks with depth only, 196 with everything on, where it was 173 and 336.
- **What a frame of small triangles waits for now is edge setup**, 111 to 150 clocks of it, most of them in its divisions. A third stage would divide that from attribute setup.
- **On the board** the FPGA is busy for 6.3 ms of a terrain's frame instead of 8.9, for 13.1 instead of 17.5 of a knot's, and for 15.2 instead of 19.1 of the heaviest Quake view; all 73 pictures are the model's.
- How it is made and tested: `hist/2026-12-30-setup-in-two-stages.md`.

## On the board

2026-12-30, with the bitstream of the day before: step 1 changes nothing in the FPGA. All 8 views of each workload, 24 frames of the Quake route and its heaviest one, 73 pictures, are the same as the model's in every pixel.

A frame from the first draw call until the FPGA has drawn it, with nothing overlapping: the PC prepares, sends, and waits. Mean of two runs, old library (before step 1) and new in turns; the FT232H link answers in whole milliseconds, more or less:

| | Before, ms | Now, ms | of it the PC prepares: before | now | FPGA busy, now |
| --- | --- | --- | --- | --- | --- |
| terrain | 27.6 | 18.1 | 11.5 | 5.4 | 8.8 |
| shuffled | 25.7 | 29.0 | 10.3 | 13.5 | 8.9 |
| knot | 38.8 | 24.0 | 12.6 | 3.1 | 17.4 |
| strips | 39.3 | 23.7 | 13.0 | 3.5 | 16.8 |
| boxes | 39.6 | 25.9 | 14.0 | 6.6 | 8.3 |
| quake, 24 frames on the route | 15.5 | 15.3 | 2.7 | 3.0 | 7.4 |
| quake, the heaviest frame | 42.1 | 37.8 | 8.6 | 7.9 | 18.9 |

- **Busy is what the replay said**, within half a millisecond.
- **The whole route,** 69 s, where sending and drawing overlap: 57.1 frames a second instead of 56.5, in two pairs of rides, 92.9% of them on time instead of 91.7 and 92.4%, 99% of the frames within 25 ms instead of 27 and 28. The 7% that are late are not new: `hist/2026-12-30-late-frames.md`. The PC takes 4.7 ms a frame at the median and took 4.0: walls share few vertices, and cutting and packing costs something.
- **`shuffled` is slower than before,** as expected: nothing to share, and the search for it costs 3 ms. `mesh.optimize` at loading is for such meshes.

## Workloads, and where they stand before step 1

`sw/host/workloads.py`, beside the Quake frames, so that no choice rests on one game. `make replay` captures them, draws them on the RTL behind the real host bridge, and prints this table (20 s; `PAK=` for the last two rows):

| Workload | What it is for |
| --- | --- |
| `terrain` | 18,432 triangles in one draw, near and far at once, and a texture that repeats beyond the range of u and v |
| `shuffled`, `optimized` | the same in random order: the worst case; and that after `optimize` |
| `knot` | a smooth closed mesh of 6,000 vertices with colours and no texture: culling within meshlets |
| `strips` | the same as triangle strips |
| `boxes` | 400 objects, each with a draw call and a transform: packing, state changes |

| 2026-12-30, before | Triangles | Vertices a triangle | Batches | Bytes a triangle | Prepare, ms | Send, ms | Frame, ms | Busy, ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| terrain | 2,351 | 2.94 | 28 | 70.6 | 9.6 | 2.7 | 14.0 | 9.1 |
| shuffled | 2,351 | 2.94 | 28 | 70.6 | 9.1 | 2.8 | 13.9 | 9.2 |
| knot | 5,488 | 2.99 | 65 | 48.0 | 12.2 | 4.6 | 24.3 | 17.4 |
| strips | 5,488 | 2.99 | 65 | 48.0 | 10.5 | 4.6 | 24.3 | 17.4 |
| boxes | 2,145 | 2.94 | 361 | 71.2 | 13.8 | 9.0 | 12.0 | 8.8 |
| quake, 24 frames on the route | 1,068 | 2.34 | 87 | 61.5 | 2.6 | 2.7 | 9.4 | 7.6 |
| quake, the heaviest frame | 4,879 | 2.35 | 287 | 60.5 | 8.0 | 9.8 | 27.5 | 19.4 |

(The route's frames are others than those of the table further up, so its mean is another one. The PC's times change by some tenths from run to run.)

## How it is checked

- The board and the model agree in every pixel, as ever.
- Old against new on the 32 frames: **not bit for bit the same**, since 1/w has another scale. The depth and the edges of triangles that are not cut stay exactly the same; how many pixels change and by how much is measured and written down before the old code goes.
- Cutting: every triangle once, in its order, never over 256 vertices; for random meshes and all the workloads.
- **Steady:** a vertex gives the same words whatever is culled or drawn beside it, and a picture stays the same in every pixel when something is added behind it.
- Each limit in the table of loose triangles has a test on either side of it.
- Deliberate faults, as for the other modules.
- Goals: for the Quake frames at most 25.3 and 9.4 ms in the table of frames above; for terrain and knot at most 0.7 vertices a triangle after `optimize` and before culling; for all, no more of the PC's time than today: 10.6 ms to prepare and 10.5 to send for the heaviest view, 3.3 and 3.2 in the mean, without the link. The scratch copy took as long to prepare (11.1 and 3.1) and
  twice as long to send, since it found equal vertices by comparing whole rows. The design knows them by their index, which is far cheaper. The workloads report preparing and sending apart.

## The order of the work

1. Workloads and the real bridge in the replay; today's numbers for all of them. **Done 2026-12-30.**
2. `mesh.py` with its tests. **Done 2026-12-30.**
3. `send_batch` in `raster.py`, and 1/w as the vertex's own. **Done 2026-12-30.**
4. The new path in `gpu.py` and `gpu_pass.py`; compare old and new. **Done 2026-12-30**, see "As built".
5. Port `walk.py`, the demos and the tests; remove the old calls and topologies. **Done 2026-12-30.** The tests of the vertex buffer itself keep the old calls, in `sim/models/vertex_buffer.py`.
6. On the board; `graphics-api.md`, `command-stream.md`, `vertex-buffer.md`, `glossary.md`, the checklist and the block diagrams brought up to date. **Done 2026-12-30**, see "On the board". With this, step 1 is done.

## Found while building: link, bridge and setup are close to each other

Before, the link was taken for what a frame waits for. As the FPGA is, it is not: with everything there from the start a frame takes 0 to 0.4 ms less. Two units behind it cost more. The **host bridge** takes a word in about seven clocks, and none while the
rasteriser makes a write wait. And **triangle setup** does one triangle at a time. But the link is right behind them. Frames in ms, today's library, with scratch versions of the two (the faster bridge takes a word in two clocks and lets two writes wait on their own). "As built" above has the numbers with shared vertices for all of them:

| | As it is | Faster bridge | Two-stage setup | Both | Both, and no link to wait for |
| --- | --- | --- | --- | --- | --- |
| terrain | 14.0 | 13.4 | 13.3 | 13.3 | 8.3 |
| knot | 24.3 | 20.8 | 20.7 | 20.7 | 15.5 |
| boxes | 12.0 | 11.9 | 11.9 | 11.9 | 7.1 |
| quake, the heaviest frame | 27.5 | 25.6 | 25.4 | 23.9 | 18.8 |
| the same with shared vertices | 25.3 | 21.8 | 21.4 | 18.2 | 17.9 |

So sharing vertices comes first: without it the general workloads gain next to nothing from faster hardware. And after steps 1 and 3 the bridge is what is left. **A faster bridge is proposed as a step of its own, not decided.** It touches one module; the scratch version knows
writes only.

## Later, and what this prepares

- **Drawing a run of vertices without indices** (GEO-08) needs a small command in the FPGA. Until then a plain list or strip has an index for each vertex, 2 bytes beside 22.
- **Transform in the FPGA** (GEO-21, "No, decided" today) would keep the meshlets of step 1 in the SDRAM and send only a matrix. That is a decision of its own.
- **Stated vertex formats** (SHD-04) are parked.
