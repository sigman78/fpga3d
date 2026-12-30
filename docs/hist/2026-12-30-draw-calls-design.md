# Draw calls and meshlets: how the design came about

*2026-12-30. A design (`../draw-calls.md`), nothing built.*

It began with a question about compact vertices: is an 8-bit index not too small, and how many real meshes have to be cut to fit 256 vertices? Looking for the answer turned up something else.

## What was found

- **No vertex was ever shared.** The FPGA has had a vertex buffer with indices since 2026-12-20, and `gpu.py` has a `draw_indexed`. But that one looks the indices up on the PC and sends three vertices for each triangle. It was
  written down under "Not done" in `graphics-api.md`, but the name suggests otherwise.
- **Looking for equal vertices in what is sent finds few:** 14% fewer bytes in the heaviest view. The PC scales 1/w and shifts u and v for each triangle, so one vertex is sent with different bits each time. That scaling
  dates from `pc_setup`; the FPGA has scaled for itself ever since it assembles triangles from the vertex buffer. With a value of the vertex's own it is 30%.
- **256 is no limit in practice.** Of 108 models 26 have more vertices, at most 658, and none needs more than three meshlets. After culling none in 32 frames had more than 231.
- **The order of the triangles matters more than the buffer's size.** A terrain in random order takes 2.9 vertices a triangle with 256 places and 2.8 with 512; in a good order 0.59. The first way to grow meshlets
  (always the triangle that adds fewest vertices) brought nothing on a terrain stored row by row, 0.68 as before. With ties going to the triangle whose vertices came first they grow round, and it is 0.58.
- **Sharing and two-stage setup need each other:** 2.2 and 2.1 ms alone, 6.1 together. Each alone only moves the wait to the other.
- **The guard band is no substitute for clipping.** The idea was that uncut triangles can share. The FPGA then walks the pixels outside the picture: 27 ms busy instead of 19.
- **The link was not what a frame waits for, but nearly.** `make replay` gave the same time for a slow link and for none, to within 500 clocks in 2.5 million. The first explanation was that its stand-in for the bridge was too slow. It was (30.8 ms where the real bridge gives
  27.5), but with the real one the link still costs 0 to 0.4 ms: the bridge and triangle setup take longer. The next guess, that a faster bridge would then help everything, held for Quake and not for the general workloads, drawn for the first time that evening: they gain 0.1 to
  3.5 ms and then wait for the link. Only with shared vertices is there something to gain behind it.

## Decided by the user

The interface is explicit and modern, with lists, strips and indexed meshes; the old calls go without a transition; compact vertices are parked; and neither hardware nor interface is fitted to Quake.

Two more came from the user's questions about the first draft. Why does a shared vertex not simply have one 1/w, without any "near"? It can: 16 significant bits are enough, and a scale taken from the neighbours would have made pictures depend on
what was culled. And can the step from polygons to triangles not be somewhere else? It can be behind the clipping, with a hint in the index buffer.

## Ideas not taken

- Packing indices into 8 bits: 0.9 ms of the link in the heaviest view, and it would fix the limit for good.
- Leaving out monsters under 8 or 16 pixels: hides the load that is to be measured.
- Finding polygons again in a list of triangles, to clip them once: only safe if they are flat, which the library cannot know.

## Angles for a write-up

A function whose name says what it does not do. Two optimisations that are worth little alone. Three bottlenecks within a few milliseconds of each other: each measurement alone names the wrong one. A second workload that overturns what the first one said.
