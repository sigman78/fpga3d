# The graphics interface on the PC

`sw/host/gpu.py` is what a program draws through, in the manner of today's graphics libraries. Under it, `gpu_pass.py` turns draw calls into batches (numpy, a whole pass at once), `mesh.py` prepares
meshes when they are loaded, and `raster.py` knows the FPGA's registers ([command-stream.md](command-stream.md)). `sw/host/walk.py` and `sw/host/workloads.py` use it.

## An example

It runs from the repo's root without a board, on the reference model, which takes the board's place as a "link":

```python
import sys

sys.path.insert(0, "sw/host")
import numpy as np

from corridor import ModelLink        # the reference model in the board's place
from gpu import Device, Sampler, perspective
from mesh import polygons

W, H = 64, 48
link = ModelLink()
device = Device(link, W, H)

check = np.indices((64, 64)).sum(axis=0) // 8 % 2                   # diagonal stripes
wall = device.create_texture(np.repeat(check[..., None], 3, axis=2) * 1.0)
mesh = device.create_buffer({"position": [(-4, -2, -8), (4, -2, -8), (4, 2, -8), (-4, 2, -8)],
                             "uv0": [(0, 1), (2, 1), (2, 0), (0, 0)]})
indices = device.create_buffer(*polygons([4]))                      # one flat face of 4 corners
solid = device.create_pipeline(depth_compare="less", cull="back")

frame = device.begin_pass(clear_color=(0, 0, 0.5), clear_depth=1.0)
frame.set_pipeline(solid)
frame.set_texture(0, wall, Sampler(mip="auto"))
frame.set_vertex_buffer(mesh)
frame.set_index_buffer(indices)
frame.set_uniforms(transform=perspective(90, W / H, 1))
frame.draw_indexed(0, indices.count)
stats = frame.end()

picture = np.array(link.mem_read(0, W * H)).reshape(H, W)           # RGB565
print(stats.polygons, stats.drawn, stats.triangles, stats.vertices, device.report())
# prints: 1 1 2 4 []
```

On the board the link is `hostlink.HostLink`, the device is made with `pages=3`, and `device.present()` follows each frame's last pass. It does not run on `ModelLink`, which has no `flush()`.

## Resources, pipelines, passes

- `Device(link, width=320, height=240, pages=1, base=0, strict=False)`: the pages of the picture in the FPGA's memory, the textures behind them.
- **Resources:** `create_texture(picture)`, or `(size=(w, h))` to draw into, with mip levels unless `mipmaps=False`; `create_buffer(columns)` for vertices (`position`, `color`, `uv0`, `uv1`),
  `create_buffer(indices, faces=...)` for indices of 16 or 32 bits. Buffers stay on the PC, which does the vertices' work.
- **Pipelines:** `create_pipeline(...)`, everything known beforehand about how something is drawn (`PipelineDesc`). They never change.
- **Passes:** `begin_pass(target=None, clear_color=None, clear_depth=None)` draws into the hidden page, or into a texture.
- In a pass, `set_pipeline`, `set_texture(unit, texture, Sampler(...))`, `set_vertex_buffer`, `set_index_buffer`, `set_uniforms`, `set_viewport`, `set_scissor` and `set_fog` hold for the draws after them.
  The draws are `draw`, `draw_indexed`, `multi_draw` and `multi_draw_indexed`.
- A draw only notes what is wanted. `end()` works out the whole pass at once and sends it, which is what makes Python fast enough. What was given to the pass must stay as it is until then, and a
  texture or a buffer cannot be written within a pass. The clear is sent at once, so the FPGA clears while the PC prepares. `end()` returns `Stats` (polygons, drawn, clipped, culled,
  triangles, times).
- The fixed vertex stage takes the uniforms `transform`, `color`, `uv0_transform`, `uv1_transform`. A vertex program in its place is a Python function over all vertices of a draw.
- Clip space is OpenGL's (-w to w). Depth goes from 0, near, to 1. Colours and alpha go from 0 to 1. Row 0 of a picture is the upper one, at v = 0.
- A texture drawn into is RGB565 with sides that are powers of two up to 256; `make_mipmaps` makes its levels. There is one depth buffer for all targets. Textures are placed one after the other
  in the memory and are not freed.

## Frames that overlap: present

`present(began)` shows the page that was drawn and goes on to the next. `began` (`time.perf_counter`) is when the frame was begun.

- A frame that is drawn within a refresh of the screen waits for that refresh: the least lag.
- A frame that would be late does not wait. With three pages, a link that has `ask()` and `began` given, `present` returns when the next frame has to begin, so that it is drawn 4 ms before its
  refresh (`SPARE_MS`): the PC prepares it while the FPGA draws this one (SPD-15). If the PC or the FPGA alone takes longer than a refresh, neither is made to stand still.
- It returns a `Presented`: `sent`, `drawn`, `ended`, `held`, the FPGA's `counters` and `refresh`. If `waited` is false, `drawn`, `counters` and `refresh` are there only after the next
  `present()` or `finish()`.

## Who does what

A program asks for what it wants, not for what there is. Each thing gets one of four answers:

- `native`: the FPGA does it.
- `pc`: the picture is as asked for, but the PC does the work, or some of it.
- `approximate`: it is drawn in the nearest way there is.
- `missing`: it cannot be done. The rest is drawn without it, or nothing is, where that would do harm. With `Device(strict=True)` this and `approximate` raise `Missing`.

`Pipeline.notes` has a pipeline's answers. `Device.report()` says what was asked for and not to be had, with how many primitives, and the item's number in [gpu-spec.md](gpu-spec.md): the
most wanted thing comes first. The answers are the same for every board: a design without something that the library needs is refused when the `Device` is made. The table is `gpu.FEATURES`; a test compares it with this one
(`print(*gpu.feature_table(), sep='\n')` writes it). What is near is the rows `approximate`, what is missing the rows `missing`.

| Feature | Answer | Item | What is done |
| --- | --- | --- | --- |
| `topology.triangles` | native | GEO-02 | lists and strips, with or without indices; quads and polygons: mesh.polygons makes triangles of them |
| `topology.lines` | pc | GEO-06 | drawn as thin rectangles; of any width |
| `topology.points` | pc | GEO-06 | drawn as squares, or as sprites |
| `fill.lines` | pc | GEO-06 | the edges of the triangles, drawn as lines |
| `index.any` | pc | GEO-09 | indices of any size: the PC cuts the mesh into parts of 256 vertices, which share them |
| `vertex.program` | pc | GEO-21 | a Python function over all the vertices of a draw |
| `cull` | pc | GEO-14 | what is turned away is not sent |
| `shade.flat` | pc | SHD-03 | each corner is sent with the first one's colour |
| `depth.compare` | native | DEP-04 | all eight |
| `depth.bias` | pc | DEP-08 | added to each corner's depth |
| `depth.bias_slope` | pc | DEP-12 | worked out for each polygon |
| `depth.only` | native | TGT-13 | no colour is written |
| `alpha_test` | native | BLD-01 | all eight compare functions |
| `blend` | native | BLD-05 | exactly one of the FPGA's modes |
| `blend.near` | approximate | BLD-11 | the mode that comes nearest |
| `blend.other` | missing | BLD-11 | no mode comes near: not drawn |
| `color_write.part` | missing | TGT-14 | all of red, green and blue are written |
| `stencil` | missing | BLD-03 | drawn without it if it lets everything pass, else not drawn |
| `logic_op` | missing | TGT-17 | drawn without it |
| `multisample` | missing | TGT-19 | drawn without it |
| `textures.two` | native | TEX-02 | two on a pixel |
| `textures.more` | missing | TEX-33 | only the first two are drawn |
| `texture_combine` | native | TEX-35 | as the FPGA has it |
| `texture_combine.mix` | native | TEX-37 | by the vertices' alpha or the second texture's |
| `color_combine` | native | TEX-26 | as the FPGA has it |
| `color_combine.replace` | pc | TEX-24 | the colour is sent as white |
| `combine.other` | missing | TEX-26 | "modulate" in its place |
| `fog.depth` | native | FOG-01 | from a table of 64 amounts |
| `fog.vertex` | missing | FOG-05 | drawn without fog |
| `texture.rgb` | native | TEX-06 | 5, 6 and 5 bits |
| `texture.cutout` | native | TEX-07 | 5 bits a colour, alpha 0 or 1 |
| `texture.alpha` | approximate | TEX-08 | 4 bits a colour and 4 of alpha |
| `texture.grey` | pc | TEX-09 | kept as a colour: 16 bits a texel, not 8 |
| `texture.size` | approximate | TEX-05 | sides that are not powers of two: resized |
| `texture.large` | approximate | TEX-04 | more than 256 texels: made smaller |
| `texture.other` | missing | TEX-32 | cube maps, 3D textures, compressed ones: none |
| `sampler.mip_auto` | pc | TEX-19 | trilinear only on surfaces where the level changes: a pixel less without |
| `sampler.filters` | approximate | TEX-17 | one filter for enlarging and reducing: that for enlarging |
| `sampler.mirror` | approximate | TEX-13 | repeats and does not mirror |
| `sampler.border` | approximate | TEX-14 | the edge's colour goes on |
| `sampler.anisotropy` | approximate | TEX-22 | one sample, from a sharper mip level the more obliquely a surface is seen |
| `sampler.lod_range` | approximate | TEX-21 | all levels are used |
| `target.texture` | native | TGT-08 | drawing into a texture of 565 colours |
| `target.alpha` | missing | TGT-09 | a texture that is drawn into has no alpha |

A **blend** is two factors and an operation. Each is worked out for 216 combinations of colour, what is there and alpha, and so is each of the FPGA's modes. The same numbers: `native`. A mode within
0.18 in the mean: `blend.near`. Else `blend.other`, and nothing is drawn. 47 of the 605 blends come out exact: the picture has no alpha, so what is there counts as opaque.

## From a draw call to batches

![From a draw call to the FPGA](diagrams/draw-calls.svg)

The FPGA's vertex buffer holds 256 vertices. The PC loads it with vertices, then sends indices that make triangles of them: one such load is a batch. A vertex that several triangles use is
worked out, sent and loaded once. `end()` does these steps:

1. **Meshlets.** The range of the index buffer that a draw names is cut into runs of polygons with at most 256 different vertices. It is cut when first drawn and kept until the indices are written.
2. **Vertex stage**, over the meshlets' vertices.
3. **Clipping**, of convex polygons, at the near and far planes and 4 pixels outside the view. What is wholly outside is dropped. A polygon that is cut gets vertices of its own.
   (Clipping only at the guard band would share more, but the FPGA then walks the pixels outside.)
4. **Division by w, viewport, culling** by the sign of the area on the screen. What is culled is not sent; the FPGA's own culling is off.
5. **Depth bias**, and texture coordinates in texels.
6. **The filter** for each surface.
7. **Packing.** What is left is put into batches by the same function that cuts meshlets (`gpu_pass.pack`). Draws that are one state to the FPGA share a batch, whatever their transforms.

**When vertices are shared:** triangle lists by index, and strips; filled, smooth shading, no `depth_bias_slope`. Otherwise each polygon has its own corners: a list without indices,
lines, points, `fill="lines"`, flat shading. Lines and points become rectangles.

**Faces.** There are no quads or polygons as topologies; `mesh.polygons` makes triangles of convex polygons and says which form one flat face. With `create_buffer(indices, faces=...)` a face that a range holds whole is clipped and culled as
one polygon, so a wall of eight corners is cut once and not six times. It is a fan around its first corner; one of more than 240 triangles stays triangles. The program answers for its being flat.

**What is sent for a vertex,** in 16-bit words: position and depth (3), colour if it varies (2), u and v for texture 0 (4), for texture 1 (4), and 1/w (2) with a texture or with colour in
perspective (`perspective_color`, the default). An index is 1 word.

- Position is in sixteenths of a pixel.
- **1/w** is a `float32` rounded to 20 significant bits (`raster.one_over_w`), in any unit. So a vertex's words do not depend on what else is in the batch.
- **u and v** in perspective must be within 2,048 texels of 0. A repeating coordinate is moved by whole textures towards 0, for a meshlet as a whole or for a polygon with vertices of its own. A
  meshlet that still reaches too far is drawn from its polygons' own vertices.
- If all vertices of a draw have one colour it goes into a register and not into the vertices. This is decided by all of them, seen or not, so the picture does not change with the view.

**Strips and fans.** Every polygon is a fan that begins with a restart (bit 15 of the index), single triangles too. In a draw with a strip topology the batch is strips: a triangle that follows the
one before it is one index more, and a cut polygon goes to and fro between its sides. In the program's indices the highest number of the type starts a strip anew.

**Filters chosen for a surface.** With `Sampler(mip="auto")` or `anisotropy`, the library chooses once for a surface, not for each triangle, or a seam would show. A surface is one range of a draw
call, or all ranges of a `multi_draw` with the same number in `groups`. `auto`: trilinear only if the mip level changes across the surface. `anisotropy`: a LOD bias towards sharper, in half
levels, by how obliquely the surface is seen. Texture 0's sampler decides. Where the order cannot change the picture (depth test "less" with writing, no blending), polygons of one state are sorted
so that the filter changes as seldom as possible.

## Meshes, at loading

`mesh.weld` makes one vertex of equal ones. `mesh.optimize` puts the triangles in an order in which neighbours follow each other, so that meshlets share more. Both are too slow for every frame,
and `optimize` changes the order of drawing, which shows with blending. What it brings: `shuffled` and `optimized` in [performance.md](performance.md).

## Where it came from

- [archive/draw-calls.md](archive/draw-calls.md): shared vertices, meshlets, faces, and the measurements behind them.
- [hist/2026-12-29-graphics-api.md](hist/2026-12-29-graphics-api.md): this interface takes the place of a small OpenGL 1.1.
- [hist/2026-12-30-shared-vertices.md](hist/2026-12-30-shared-vertices.md): what came up when vertices were shared.
- [hist/2026-12-30-frames-side-by-side.md](hist/2026-12-30-frames-side-by-side.md): `present` and overlapping frames.
