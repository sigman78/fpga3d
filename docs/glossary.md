# Glossary

The terms this project uses, with the names they have in the code. A thing that has a term of art is called by it; plain English is for the sentences around it. Registers and word layouts are in
[command-stream.md](command-stream.md).

## Geometry

| Term | Meaning here |
|---|---|
| vertex | A point of a triangle with its attributes, in screen space: already transformed, lit and projected by the PC |
| vertex position | x and y in sixteenths of a pixel (signed 12.4), and depth z (16 bits, smaller is nearer) |
| vertex attribute | What is interpolated across a triangle: depth, colour (red, green, blue, alpha), texture coordinates, 1/w |
| texture coordinates | u, v in texels; u2, v2 for the second texture. In perspective the interpolated values are S = u/w, T = v/w and Q = 1/w |
| 1/w (Q) | Reciprocal of the homogeneous w: larger is nearer. Sent as a 32-bit float, which the library rounds to 20 bits |
| vertex buffer | The FPGA's memory of 256 vertices, 16 words each, in block RAM. It holds screen-space vertices |
| index | The 8-bit number of a vertex in the vertex buffer (`RAST_INDEX`). The index that completes a triangle draws it |
| primitive topology | How indices make triangles: list, strip or fan (`RAST_PRIM`) |
| primitive restart | Bit 15 of an index: a new strip or fan begins here |
| primitive assembly | Reading a triangle's three vertices from the vertex buffer and preparing the input of setup (`rast_prim_assembly`). The first of the two setup stages |
| triangle setup | What the rasteriser's inner loop needs, from the three vertices: edge setup and attribute setup. All in the FPGA |
| edge setup | Rows and edges (each edge's x, step and error term) from the positions, exactly (`rast_edge_setup`) |
| attribute setup | Each attribute's start and its gradients per row and per pixel (`rast_attr_setup`), by a reciprocal of the area |
| gradient, interpolant | An attribute's change per pixel or per row; and the attribute as the inner loop carries it |
| winding, back-face culling | Clockwise or counter-clockwise on the screen, in index order; dropping triangles by it (`RAST_PRIM` bits 3:2; the library culls on the PC) |
| degenerate, rejected | Zero area, or no pixel row of the target between top and bottom: not drawn and not counted |
| fill rule | A pixel is drawn if its centre is inside; on a shared edge exactly one triangle draws it |

## Draw calls, on the PC

| Term | Meaning here |
|---|---|
| batch | One load of the vertex buffer and what is drawn of it: `Raster.send_batch` (arrays), `Raster.draw_batch` (lists) |
| meshlet | A run of a mesh's polygons with at most 256 different vertices, cut once and kept (`gpu_pass.Meshlets`) |
| face | A flat convex polygon made of several triangles, so that they are clipped and culled as one (`mesh.polygons`) |
| `Device`, `Pipeline`, `Pass`, `Buffer`, `Texture` | The graphics interface of `sw/host/gpu.py` ([graphics-api.md](graphics-api.md)) |
| native, pc, approximate, missing | The four ways that interface answers for a feature |
| `Raster`, `Gfx` | The libraries below it: the rasteriser's registers (`raster.py`), the 2D accelerator (`gfx.py`) |
| workloads, replay | General test scenes (`sw/host/workloads.py`), drawn on the RTL by `make replay` |

## Texturing

| Term | Meaning here |
|---|---|
| texel, texel format | A texture's pixel; RGB565, ARGB1555 or ARGB4444 (`RAST_TEX_SIZE` bits 10:9) |
| Morton order | Addresses made of x's and y's bits in turn: how textures lie in memory, and a surface that draws into one (`RAST_MODE` bit 8) |
| addressing: repeat, clamp | Beyond the edge the texture again, or the edge's texel; chosen for u and v each |
| mip level, mip chain | Half-size copies of a texture, down to 1x1 |
| LOD, triangle LOD | Which level a pixel is drawn from. The triangle LOD is one number a triangle, in sixteenths of a level, made by setup (`rast_triangle_lod`) and adjusted per pixel by its distance |
| LOD bias | A number added to the LOD, or a level forced (`RAST_TEX_LOD`) |
| bilinear, trilinear | A weighted mean of four texels; of that in two mip levels |
| visit | One pass of a pixel through the one texture unit: one, plus one each for trilinear, a second texture, and its trilinear |
| second texture | A pixel's other texture, with its own coordinates (`RAST_TEX2_*`) |
| combine mode | How the two textures make one colour (modulate, modulate 2x, add, add signed, or mixed by an alpha). Not the blend mode |
| colour combine mode | How the texture colour is combined with the vertex colour: modulate, modulate 2x, add, add signed, decal (`RAST_COMBINE`) |
| light map | A coarse second texture saying how much light falls on a surface |
| texture cache, block | 1,024 blocks of 64 texture words in block RAM (`rast_cache`), fetched when a pixel needs one |
| cache flush | Invalidating the cached blocks after texture words changed (`RAST_CTRL` bit 1) |

## Pixels

| Term | Meaning here |
|---|---|
| surface, render target | A rectangle of RGB565 pixels in the SDRAM that is drawn into |
| pipeline, stage | The rasteriser's way of a pixel (`rast_engine`), a step of one clock of it |
| depth compare function | never, less, equal, lequal, greater, notequal, gequal, always (`RAST_DEPTH` bits 18:16) |
| depth clear value, depth-only | What a clear writes; drawing that writes depth and no colour (`RAST_DEPTH` bit 19) |
| early depth test | The depth test before texturing; the depth is written at the end |
| alpha | A pixel's opacity, 0 to 255: the constant alpha times the texture's times the vertex alpha |
| alpha test | A pixel is drawn only if its alpha passes a compare against a reference value (`RAST_ALPHA_TEST`) |
| cut-out | A shape made by transparent texels and the alpha test |
| blend mode | Alpha blending, additive, multiplying, premultiplied alpha (`RAST_BLEND` bits 10:9) |
| source and destination factor | The general form of blending, with factors chosen from lists (not built, BLD-11) |
| opaque, translucent | Drawn without and with blending |
| fog table | 64 amounts of fog by depth (`rast_fog`) |
| scissor rectangle | The part of the target that triangles draw into (`RAST_SCISSOR_MIN`, `_MAX`) |
| dithering | A 4x4 ordered pattern from 8 bits a part to 5, 6 and 5 |

## System and timing

| Term | Meaning here |
|---|---|
| register bus, host bridge | 16-bit addresses, 32-bit data; `host_bridge` turns the link's bytes into its reads and writes |
| serial line, FT232H link | The two host ports ([ft232h-link.md](ft232h-link.md)); `--link uart` or `ft245` |
| capability, version | A bit of `RAST_CAPS` for something a design may lack; its bits 31:24, which change when a register or command changes meaning |
| reference model, exact setup | `sim/models/raster_model.py`, what is drawn; `sim/models/exact_setup.py`, the same setup in exact fractions |
| `BufferRaster`, `primitives`, `make_vertex` | `sim/models/vertex_buffer.py`: for hardware tests, the vertex buffer by hand, one triangle at a time |
| `assemble`, `edge_setup_words`, `attr_setup_words` | The model's primitive assembly, edge setup and attribute setup |
| start screen | The picture written into the framebuffer after a reset (`rtl/video/start_screen.sv`) |
| input latency | From a key press to the frame that shows it, up to the middle of the screen |
| input-to-photon latency | The whole of it, with keyboard and monitor |
| missed vsync | A frame not ready for its refresh, so the one before is shown again |
| seed, placement | One run of nextpnr from one random start ([timing-notes.md](timing-notes.md)) |
| TEX-12, DEF-03 and such | Items of the checklist in [gpu-spec.md](gpu-spec.md) |

## Old names in hist/ and archive/

| Old | Now |
|---|---|
| corner; kept corners, memory of corners | vertex; vertex buffer |
| values, values at the corners, stepped values | vertex attributes, interpolants |
| values' set-up, `rast_values`; `rast_setup` | attribute setup; edge setup |
| gathering, `rast_gather` | primitive assembly |
| by numbers, the kept way; kind; leave out | indexed; primitive topology; culling |
| `RAST_CORNER_AT`, `RAST_CORNER`, `RAST_KIND`, `RAST_DRAW` | `RAST_VTX_ADDR`, `RAST_VTX_DATA`, `RAST_PRIM`, `RAST_INDEX` |
| LOD base, level word | triangle LOD |
| `gradients`, `pc_setup` (all setup on the PC); `vertices`, `unindexed` (three vertices, no indices); `positions` | removed formats; vertices and indices are the only one |
| `RAST_PARAM`, `send_as`, mode bit 11 | removed with those formats |
| `load_vertices`, `draw_indexed` (of `Raster`), `keep`, `draw` | `Raster.draw_batch`, `send_batch` |
| `near_plane`, `nearest` | gone: 1/w is the vertex's own |
| `TEX_LOAD`, texture store | gone: the texture cache |
| `edges-in-fpga`, `values-in-fpga`, `corners-kept` (document names) | the designs of edge setup, attribute setup and the vertex buffer, now in `archive/` |

## Where it came from

- [hist/2026-12-20-terminology.md](hist/2026-12-20-terminology.md): the change to standard terms.
- [archive/vertex-buffer.md](archive/vertex-buffer.md), [archive/draw-calls.md](archive/draw-calls.md): vertex buffer, batches and meshlets.
- [hist/2026-12-30-one-triangle-format.md](hist/2026-12-30-one-triangle-format.md): the removal of the other formats.
