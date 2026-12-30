# Archive

Designs and plans of what is built, as they were written: partly before the work, with notes added while it went on. They show why something is as it is and what else was looked at. They are not
kept up to date: registers, names and numbers in them may be of their day. What is so now is in the documents one level up.

| Document | What it was | Now in |
| --- | --- | --- |
| [plan.md](plan.md) | Scope, roadmap and the steps of the first two weeks, from the first video signal to the Quake 2 level | [../plan.md](../plan.md) |
| [review-2026-12-19.md](review-2026-12-19.md) | A review of the whole design on its second day: faults, gaps in the tests, simplifications | [../plan.md](../plan.md), what is open |
| [goal-10k-tris.md](goal-10k-tris.md) | What 10,000 triangles a frame would take, stage by stage | [../performance.md](../performance.md), [../plan.md](../plan.md) |
| [speedup-loop.md](speedup-loop.md) | How to shorten the round of change, check and placement | [../timing-notes.md](../timing-notes.md) |
| [edge-setup.md](edge-setup.md) | Edge setup in the FPGA | [../triangle-setup.md](../triangle-setup.md) |
| [attribute-setup.md](attribute-setup.md) | The gradients of depth, colour and texture coordinates in the FPGA, with divisions | [../triangle-setup.md](../triangle-setup.md) |
| [attribute-reciprocal.md](attribute-reciprocal.md) | The same with one reciprocal a triangle: 64 clocks and not 1,048 | [../triangle-setup.md](../triangle-setup.md) |
| [vertex-buffer.md](vertex-buffer.md) | The vertex buffer and indexed triangles | [../triangle-setup.md](../triangle-setup.md) |
| [triangle-lod.md](triangle-lod.md) | The mip level of a triangle, worked out in the FPGA | [../triangle-setup.md](../triangle-setup.md) |
| [two-textures.md](two-textures.md) | A second texture on a pixel, and the split texture cache | [../texturing.md](../texturing.md) |
| [second-texture-mip-levels.md](second-texture-mip-levels.md) | Mip levels for the second texture | [../texturing.md](../texturing.md) |
| [alpha.md](alpha.md) | Texel formats with alpha, the alpha test, blending | [../colour-and-alpha.md](../colour-and-alpha.md) |
| [vertex-alpha.md](vertex-alpha.md) | Alpha at the vertices, and how colours are combined | [../colour-and-alpha.md](../colour-and-alpha.md) |
| [perspective-colour.md](perspective-colour.md) | Colour and alpha through the division for each pixel | [../colour-and-alpha.md](../colour-and-alpha.md) |
| [draw-calls.md](draw-calls.md) | Draw calls, meshlets and shared vertices; one triangle format; setup in two stages | [../graphics-api.md](../graphics-api.md), [../performance.md](../performance.md) |
| [ft232h-link.md](ft232h-link.md) | The fast link, with the order in which it was brought up | [../ft232h-link.md](../ft232h-link.md) |
| [register-bus-notes.md](register-bus-notes.md) | Ideas for a command FIFO, packets and fences in the place of register writes | [../command-stream.md](../command-stream.md) |
