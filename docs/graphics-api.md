# The graphics interface on the PC

`sw/host/gpu.py`, since 2026-12-29. What a program draws through, in the manner of today's graphics libraries; below it is `raster.py`, which knows the FPGA's registers.
`sw/host/walk.py` is a program that uses it. It took the place of `gl.py`, which was a small part of OpenGL 1.1.

## In three parts

- **Resources**, made once: textures, vertex buffers, index buffers. A texture and a buffer can be written later, in part.
- **Pipelines**, made once and never changed: everything about how something is drawn that is known beforehand (blending, depth, culling, how textures are combined, a vertex program...).
- **Passes.** A pass draws into the picture or into a texture. `set_...()` chooses a pipeline, textures with their samplers, buffers, and uniforms (values such as the
  transform); `draw`, `draw_indexed`, `multi_draw` and `multi_draw_indexed` draw. `end()` works everything out at once and sends it, which is what makes Python fast enough. `Device.present()` shows the picture.

```python
device = Device(link, pages=3)
wall = device.create_texture(picture)
mesh = device.create_buffer({"position": places, "uv0": texture_coordinates})
glass = device.create_pipeline(depth_compare="less", depth_write=False, blend="alpha")

frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
frame.set_pipeline(glass)
frame.set_texture(0, wall, Sampler(mip="auto"))
frame.set_vertex_buffer(mesh)
frame.set_uniforms(transform=perspective(90, 4 / 3, 4) @ view)
frame.draw(0, mesh.count)
frame.end()
device.present()
```

**`present(began)`** paces a live program: `began` is when the frame was begun. A frame that is drawn within a refresh of the screen waits for the next one; where frames take longer, the next begins while
this one is still drawn, just early enough (SPD-15; needs three pages). What it returns, `Presented`, then has `drawn`, `counters` and `refresh` only after the next `present()` or `finish()`.

## It can say more than the FPGA can do

A program asks for what it wants, not for what there is. Each thing gets one of four answers:

| Answer | What it means | With `Device(strict=True)` |
| --- | --- | --- |
| `native` | the FPGA does it | |
| `pc` | the picture is as asked for, but the PC does the work, or some of it | |
| `approximate` | it is drawn in the nearest way there is | raises `Missing` |
| `missing` | it cannot be done. The rest is drawn without it; or nothing is, where that would do harm (a stencil test that would have kept pixels out, a blend that nothing comes near) | raises `Missing` |

`Pipeline.notes` has a pipeline's answers. **`Device.report()` says what a program asked for and did not get, with how many primitives were drawn with it and the item's
number in `gpu-spec.md`**: run a game, and the list is what the FPGA should learn next, the most wanted first. When it has learnt something, one line of `FEATURES` changes and no program does.

A capability that the design on the board lacks is `missing` there, whatever the table says.

## The list

`gpu.FEATURES`; a test compares it with this table.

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

## Blending

A blend is two factors and an operation, as everywhere. There is no list of which are good: each is worked out for 216 combinations of colour, what is there, and alpha, and so is each of the
FPGA's modes. The same numbers: `native`. Some mode within 0.18 in the mean: `blend.near`, for example twice the product for the product. None: `blend.other`, and nothing is
drawn. Drawing it opaque or leaving it out never counts as near.

47 of the 605 blends come out exact, more than have a mode of their own: the picture has no alpha, so what is there counts as opaque; and `one, one`, which games use for
lights, is the additive mode with all alphas left out.

## Decisions

- **Vertex buffers stay on the PC**, since it does the vertices' work. The interface does not say where they are.
- **A vertex program is a Python function** over all vertices of a draw at once. It costs nothing to have one while the PC does this work, and it does what would else need features of
  its own: lighting, moving water, a monster between two of its poses.
- **OpenGL's clip space** (z from -w to w), for a layer of OpenGL 1.1 that a real game could draw through. That layer comes on top of this and is not here.
- **Triangle lists and strips, lines and points, and no quads, fans or polygons**, as in WebGPU. `mesh.polygons` makes triangles of polygons, and says which belong to one flat face, so that a wall of eight corners is clipped once and not six times.
- **Indices are 16 or 32 bits without sign.** The highest number starts a strip anew.
- **`fill="lines"` draws the edges of each triangle**, also those between two triangles of one face.
- **A texture or a buffer cannot be written within a pass**, which draws only when it ends. A new texture can be made.

## Meshes

- **A vertex that several triangles use is worked out and sent once**, if the indices say so, or a strip does. Nothing is compared while drawing. `mesh.weld` makes one of equal vertices, and `mesh.optimize` puts the triangles in an order in
  which neighbours follow each other; both are for loading a mesh, not for a frame.
- **`create_buffer(indices, faces=...)`** says which triangles in a row are one flat convex face, as `mesh.polygons` makes them. It is a hint: they are culled and clipped as one, and the picture stays the same but for rounding.
- **With `mip="auto"` or `anisotropy`, the library chooses once for each draw call, not once for each triangle:** whether to filter between two mip levels, and how much sharper to draw what is seen obliquely. It looks at all triangles of the draw that are in view. So a floor made of many triangles has no seams between them. Draws of a `multi_draw` with the same number in `groups` are chosen for together.
- How it works, and what it brings: `draw-calls.md`.

## Not done

- `mirror` could be exact for textures up to 128 texels, by keeping the mirrored picture as well.
- Two passes for what one cannot do (a third texture, some blends).
