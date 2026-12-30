# Glossary

The terms this project uses for the rasteriser, and the names they replaced. Until 2026-12-20 the
rasteriser's code and documents used home-made plain-English words for things that have standard
names in graphics hardware ("corner" for vertex, "kept corners" for the vertex buffer, and so on).
The terminology pass of that date replaced them everywhere except in `docs/worklog.md`, which is
append-only, and in the file names under `docs/hist/`, which the worklog refers to.

Rule from here on: a thing that has a term of art is called by it. Plain English is for the
sentences around the terms.

## Terms

| Term | Meaning here | Was called |
| --- | --- | --- |
| vertex | One of a triangle's three points, with its attributes. Screen space: already transformed, projected and lit by the PC | corner |
| vertex position | A vertex's x and y in sixteenths of a pixel (12.4 fixed point, signed), and its depth z | the corner's x and y |
| vertex attribute | What is interpolated across the triangle: depth, colour (R, G, B), texture coordinates (u, v), 1/w | value at the corner, stepped value |
| texture coordinates | u, v in texels. With perspective correction the interpolated ones are S = u/w, T = v/w and Q = 1/w | the place in the texture |
| 1/w (Q, rhw) | Reciprocal of the homogeneous w: larger is nearer. What perspective correction divides by per pixel | how near, w |
| vertex buffer | The FPGA's memory of 256 vertices, 16 words each, in four block RAMs. Post-transform: it holds screen-space vertices. Small and on-chip, so nearer to the N64 RSP's vertex buffer than to a Direct3D one | kept corners, memory of corners |
| index | An 8-bit number of a vertex in the vertex buffer | (a corner's) number |
| index stream | The indices written to `RAST_INDEX` | the numbers |
| indexed triangle, indexed drawing | A triangle given as three indices | triangle by numbers, the kept way |
| primitive topology | How indices make triangles: triangle list, triangle strip, triangle fan | kind |
| primitive restart | Bit 15 of an index word: start a new strip or fan with this index | begin anew |
| primitive assembly | Reading a triangle's three vertices from the vertex buffer and making the setup's input of them (`rast_prim_assembly`) | gathering |
| winding (order) | Whether a triangle's vertices go clockwise (CW) or counter-clockwise (CCW) on the screen, in index order | the way they go round |
| back-face culling | Dropping triangles by their winding: `RAST_PRIM` bits 2 and 3 | leaving out |
| triangle setup | Working out what the rasteriser's inner loop needs from the three vertices. Two parts: | set-up |
| edge setup | Edge parameters (first row, row counts, each edge's x, slope and error terms) from the vertex positions (`rast_edge_setup`) | rows and edges from corners, the first set-up |
| attribute setup | Each attribute's start value and its gradients per row and per pixel, from its three per-vertex values (`rast_attr_setup`) | values' set-up, the second set-up |
| gradient | An attribute's change per pixel (d/dx) or per row | step |
| interpolant | An attribute as the inner loop carries it: start value plus gradients | stepped value |
| degenerate triangle | Zero area: the three vertices on one line. Rejected by edge setup | nothing to draw |
| rejected | Not drawn and not counted: degenerate, or no pixel row of the surface between its top and bottom vertex | nothing to draw |
| mip level, mip chain | A texture's half-size copies, down to 1x1 | smaller copies |
| LOD, triangle LOD | Level of detail: which mip level a pixel is drawn from, the log2 of how many texels a step of one pixel covers. The triangle LOD is one number a triangle (signed, sixteenths of a level): how dense the texture is on it, as the LOD at a reference distance. The FPGA adjusts it for each pixel's distance | "LOD base" (the library's `mip_base`, for `pc_setup`, still has that name); level, the level's base, the level's word |
| second texture | The other of a pixel's two textures, with texture coordinates of its own, u2 and v2 (`RAST_TEX2_*`): `two-textures.md` | "light map", which is one use of it |
| combine mode | How a pixel's two textures become one colour: modulate (their product), modulate 2x, add, add signed; or mixed by the vertices' or the second texture's alpha (TEX-37). Not the blend mode, which is about the framebuffer | "once", "twice" |
| colour combine mode | How the texture's colour, or that of the two together, is combined with the vertex colour: modulate, modulate 2x, add, add signed, decal (`RAST_COMBINE`, TEX-26) | (new) |
| light map | A coarse second texture that says how much light falls on a surface, combined by modulate | (new) |
| visit (of the texture unit) | One pass of a pixel through the texture unit, a clock each: one normally, two with trilinear filtering (one a mip level), one more for a second texture | "goes through twice" |
| bilinear filtering | A texel is the weighted mean of the four around the sample point | a mix of four texels |
| trilinear filtering | Bilinear in two adjacent mip levels, and the weighted mean of those | a mix of two levels |
| Morton order | A surface's pixels addressed by interleaved x and y bits, as textures are stored | a texture's order |
| texture cache flush | Invalidating the cached texture blocks (`RAST_CTRL` bit 1) | forgetting |
| depth compare function | Which outcome of comparing a pixel's depth with the depth buffer's lets the pixel pass: never, less, equal, lequal, greater, notequal, gequal, always (`RAST_DEPTH` bits 18:16) | (new 2026-12-20; before only "nearer") |
| depth clear value | What a depth clear writes into every word (`RAST_DEPTH` bits 15:0) | "far" |
| depth-only pass | Drawing that writes depths and leaves the surface's colours (`RAST_DEPTH` bit 19): a colour write mask of one bit | (new) |
| alpha blending | Mixing a pixel with what the framebuffer has at its place: alpha of the pixel, the rest of what is there (`RAST_BLEND` bit 8) | mixing with what is there |
| input latency | From a key press to the frame that shows it on the screen. As `walk.py` works it out: key polling, CPU time, sending, drawing, waiting for vsync, and scanout to the middle of the screen | key to light, lag from key to light |
| input-to-photon latency (click-to-photon) | The whole of it, with the keyboard and the monitor too. Only a slow-motion film shows it (`walk.py --flash`) | (the same) |
| missed vsync, dropped frame | A frame that was not ready for its refresh, so the one before it was shown again | a picture that stood for two refreshes |
| early depth test (early-Z) | The depth test in front of the texturing, for each pixel (SPD-13) | depth test before the texture |
| blend mode | One of the fixed ways a pixel is combined with what the framebuffer has: alpha blending, additive, multiplying (BLD-10), premultiplied alpha (BLD-16). Chosen by `RAST_BLEND` bits 10:9 | "table of blend factors" (wrong: there is no table) |
| blend factors: source factor, destination factor | The general form of blending: the pixel times one factor plus what is there times another, each factor chosen from a list (zero, one, a colour, an alpha). "Configurable blend factors" when the design lets a program choose them (BLD-11, not built) | "factor table". *Table* is for a real table of values: the fog table, the reciprocal table |
| premultiplied alpha | A colour that has already been multiplied by its alpha, in the texture; and the blend mode that takes it so: the pixel plus the rest of its alpha of what is there | (new) |
| additive blending | Alpha of the pixel added to what is there, saturating (`RAST_BLEND` bit 9) | adding |
| alpha | A pixel's opacity, 0 to 255: the blend weight, and what the alpha test compares. Here the constant alpha times the texture's alpha | (unchanged) |
| constant alpha | The alpha that is one value for everything drawn while it stands (`RAST_BLEND` bits 7:0) | (new) |
| vertex alpha | The alpha at a triangle's vertices, interpolated for each pixel like a colour: a factor of the pixel's alpha (`RAST_MODE` bit 12, `vertex-alpha.md`) | (new) |
| texture alpha | The alpha a texel carries, in a texture whose texel format has one | (new) |
| capability | Something a bitstream may or may not have, with a bit of its own in `RAST_CAPS` (CMD-05): attribute setup, blending, the scissor rectangle | "what the design has" |
| version (of the registers) | The number in `RAST_CAPS` bits 31:24: it goes up when a register, a parameter word or a command changes its meaning | (new) |
| scissor rectangle | The part of the render target that triangles draw into (`RAST_SCISSOR_MIN`, `RAST_SCISSOR_MAX`) | (new) |
| texture addressing: repeat, clamp | What a texture coordinate beyond the texture's edge gives: the texture again, or the edge's texel (`RAST_TEX_SIZE` bits 11 and 12, for u and for v) | "wraps around" for repeat |
| texel format | What a texel's 16 bits are: RGB565, ARGB1555, ARGB4444 (`RAST_TEX_SIZE` bits 10:9) | (new) |
| alpha test | Drawing a pixel only if its alpha passes a compare function against a reference value (`RAST_ALPHA_TEST`); a failed pixel writes nothing | (new) |
| alpha reference value, alpha compare function | The two halves of the alpha test: bits 7:0 and 10:8 of `RAST_ALPHA_TEST` | (new) |
| cut-out | A shape made by a texture's transparent texels and the alpha test, not by triangles | (new) |
| translucent, opaque | Drawn with blending, and without | see-through, solid |
| submission format | How the PC sends a triangle: one of the three below | way |
| surface | A rectangle of 16-bit pixels in the SDRAM that is drawn into: a render target | (unchanged) |

## Submission formats

Each later one moves a stage of the pipeline from the PC into the FPGA. The names are of 2026-12-22.

| Format | What the PC sends for a triangle | The FPGA does | Was called |
| --- | --- | --- | --- |
| `pc_setup` (**obsolete**) | Edge parameters and attribute gradients: the full output of triangle setup. For designs without triangle setup and for comparing with; not for new programs | rasterisation | `gradients`; before that edges |
| `unindexed` | Three vertices with their attributes | triangle setup | `vertices`; before that values |
| `indexed` | Vertices into the vertex buffer, then indices | primitive assembly, culling, triangle setup | kept |
| (removed 2026-12-22) | Three vertex positions, then attribute gradients | edge setup | `positions`; before that corners |

## Registers and constants

| Now | Was |
| --- | --- |
| `RAST_VTX_ADDR` (+0x44) | `RAST_CORNER_AT` |
| `RAST_VTX_DATA` (+0x48) | `RAST_CORNER` |
| `RAST_PRIM` (+0x4C) | `RAST_KIND` |
| `RAST_INDEX` (+0x50) | `RAST_DRAW` |
| `PRIM_LIST`, `PRIM_STRIP`, `PRIM_FAN` | `KIND_LIST`, `KIND_STRIP`, `KIND_FAN` |
| `PRIM_CULL`, `PRIM_CULL_CCW` | `KIND_CULL`, `KIND_OTHERS` |
| `INDEX_RESTART` | `DRAW_ANEW` |
| `MODE_SETUP` (mode bit 11: triangle setup; bit 12 is `MODE_VERTEX_ALPHA` now) | `MODE_EDGE_SETUP` (bit 11) and `MODE_ATTR_SETUP` (bit 12); before that `MODE_CORNERS`, `MODE_VALUES` |
| `VTX_COUNT` (256) | `KEPT` |
| `V_X`, `V_Y`, `V_Z`, `V_RG`, `V_B`, `V_U`, `V_V`, `V_W` | `K_X` ... `K_W` |

## Modules and files

| Now | Was |
| --- | --- |
| `rtl/rast/rast_edge_setup.sv` | `rast_setup.sv` |
| `rtl/rast/rast_attr_setup.sv` | `rast_values.sv` |
| `rtl/rast/rast_prim_assembly.sv` | `rast_gather.sv` |
| `sim/cocotb/tb_edge_setup.sv`, `test_rast_edge_setup.py` | `tb_setup.sv`, `test_rast_setup.py` |
| `sim/cocotb/tb_attr_setup.sv`, `test_rast_attr_setup.py` | `tb_values.sv`, `test_rast_values.py` |
| `sim/cocotb/tb_prim_assembly.sv`, `test_rast_prim_assembly.py` | `tb_gather.sv`, `test_rast_gather.py` |
| `docs/edge-setup.md` | `docs/edges-in-fpga.md` |
| `docs/attribute-setup.md` | `docs/values-in-fpga.md` |
| `docs/vertex-buffer.md` | `docs/corners-kept.md` |

## Library (`sw/host/raster.py`)

| Now | Was |
| --- | --- |
| `Raster.draw_batch(points, indices, topology, colors, uvs, ws)` (since 2026-12-30) | `Raster.load_vertices(...)` and `draw_indexed(...)`; before that `keep(...)` and `draw(...)` |
| `cull="cw"`, `cull="ccw"` | `leave_out="clockwise"`, `"anticlockwise"` |
| (removed 2026-12-30: a batch loads its own vertices) | `Raster.alloc_vertices(count)`, before that `Raster.free(count)` |
| (removed 2026-12-30: 1/w is the vertex's own) | `Raster.near_plane(distance)`, before that `Raster.nearest(distance)` |
| `Raster.indexed` | `Raster.by_numbers` |
| (removed; use `Raster.send_as(fmt)`) | `Raster.edge_setup(on)`, `Raster.attr_setup(on)`; before that `Raster.corners(on)`, `Raster.values(on)` |
| `Raster.send_as(fmt)`, `FORMATS`, `format_of(link)` | `send_as(way)`, `WAYS`, `way_of(link)` |
| `triangle_words(..., fpga_setup=)` | `edge_setup=`, `attr_setup=`; before that `corners=`, `values=` |
| `primitives(indices, topology)`, in `sim/models/vertex_buffer.py` | `by_numbers(numbers, kind)` |
| `make_vertex`, `vertex_words`, `Vertex` | `kept_corner`, `kept_words`, `Kept` |
| `demo --format`, `check --format` | `--way`; `--format pc_setup` was also `--gradients`, before that `--edges` |

## Model (`sim/models/raster_model.py`)

| Now | Was |
| --- | --- |
| `VTX_ADDR`, `VTX_DATA`, `PRIM`, `INDEX` | `CORNER_AT`, `CORNER`, `KIND`, `DRAW` |
| `assemble(vertices, mode)` | `gather(kept, mode, level)` |
| `edge_setup_words`, `edge_words` | `corner_words`, `corner_edge` |
| `vertex_attrs`, `attr_setup_words` | `corner_values`, `value_words` |
| `sort_by_y` | `top_to_bottom` |
| `RasterModel.vertices`, `.indices`, `.rejected`, `.indexed_count` | `.kept`, `.numbers`, `.nothing`, `.numbered` |
| `BlockCache.flush()` | `BlockCache.forget()` |

## Signals in `rast_regs.sv` and other modules

| Now | Was |
| --- | --- |
| `setup_on` (triangle setup, mode bit 11) | `edge_on`, `attr_on`, `attr_list`; before that `corners`, `values`, `at_corners` |
| `edge_*`, `attr_*`, `asm_*` (each module's signals) | `setup_*`, `values_*`, `gather_*` |
| `vtx_index`, `vtx_word`, `vtx_we`, `vtx_waddr`, `vtx_wdata` | `corner_no`, `corner_word`, `keep_we`, `keep_at`, `keep_word` |
| `topology`, `cull`, `culled` | `kind`, `cull`, `left_out` |
| `idx_seen`, `idx_first`, `idx_prev`, `strip_odd` | `seen`, `first_no`, `second_no`, `odd` |
| `tri_indices`, `tri_odd` | `three`, `three_odd` |
| `lod_word` (of `rast_triangle_lod`); there is no wait for it | `lod_base`, `lod_wait`; before that `level`, `waiting` |
| `indexed`, `index_we`, `index_word` | `by_numbers`, `draw_we`, `draw_word` |
| `IW` (index width) | `NW` |
| `asm_shade`, `asm_texture`, `asm_persp` | `g_shade`, `g_texture`, `g_persp` |
| ports `verts`, `verts_q`, `reject`, `indices` | `corners`, `kept`, `none`, `numbers` |
| `V_LAST` in `rast_prim_assembly` | `K_LAST` |
| `C_FLUSH`, `flush_at` in `rast_cache` | `C_FORGET`, `forget_at` |
