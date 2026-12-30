# Graphics unit specification and checklist

*Written 2026-12-21 from the design as it is on `main` (commit fdf20d7). It lists what the
graphics unit can do, item by item, the way a graphics API's capability list does, and gives
each item a status. It is the place to decide what comes next from, in place of adding
features one at a time. Every item has had a reference since 2026-12-21 (see "References"
below).*

## How to read it

| Status | Means |
| --- | --- |
| **Done** | Built, in the reference model, compared with the model pixel for pixel in simulation, and checked on the board |
| **Planned** | Written down as to be done: in `plan.md`, `goal-10k-tris.md`, or postponed by a decision |
| **Missing** | Not built and not planned, but a unit of this class is expected to have it. A candidate for the plan |
| **No** | Decided: will not be added. The reason is given |
| **No?** | Proposed here as "will not be added". Not decided by anyone yet: see the list at the end |

Registers are those of `rtl/rast/rast_regs.sv`; `sim/models/raster_model.py` says exactly what
is drawn. Terms are in `glossary.md`.

### References

Every item has a reference, an area and a number: `TEX-12`, `DEP-08`, `DEF-03`. It is how an
item is named everywhere else: in commit messages, the worklog, history entries, comments in
the code and the tests, and in talk.

| Area | Is | Section |
| --- | --- | --- |
| `LIM` | Limits: ranges and sizes | 2 |
| `TGT` | Render target and display | 3 |
| `DEP` | Depth buffer | 4 |
| `GEO` | Geometry: primitives, culling, setup | 5 |
| `ATT` | Vertex attributes | 6 |
| `VTX` | Vertex combinations | 6 |
| `SHD` | Shading | 6 |
| `TEX` | Texturing | 7 |
| `FOG` | Fog | 8 |
| `BLD` | Tests and blending | 9 |
| `BLT` | 2D unit | 10 |
| `CMD` | Commands, state and status | 11 |
| `SPD` | Speed: measured figures and speed goals | 13 |
| `DEF` | Known defects and rough edges | 14 |

The rules, so that a reference written down today still means the same thing later:

- A reference is for good. It is never given to another item, and items are never renumbered,
  whatever order the tables are in.
- A new item takes the next free number of its area and goes where it belongs in its table,
  so the numbers in a table need not be in order.
- An item that is dropped or merged stays in its table, struck through, with a note saying
  where it went.
- When an item's status changes, the reference stays and the commit that changes it names it.
- A defect (`DEF`) that is fixed stays in its table with the status **Fixed** and the commit.

## 1. What it is

A fixed-function rasteriser of the 3dfx Voodoo 1's class: it takes triangles in screen space,
already transformed, lit and clipped to the near plane by the PC, and draws them with a depth
buffer, Gouraud shading, one perspective-correct texture with bilinear or trilinear filtering,
fog, an alpha test and alpha blending into an RGB565 surface in SDRAM. Unlike the Voodoo 1 it
does triangle setup itself and has a small vertex buffer with indexed lists, strips and fans.

| | |
| --- | --- |
| Device | ULX3S, Lattice ECP5 LFE5U-85F; 32 MB SDRAM (16 M words of 16 bits) |
| System clock | 83.33 MHz |
| Size | about 29,500 LUTs placed, carries and small memories among them (18,400 as synthesised), 17,400 flip-flops, 175 of 208 block RAMs, 42 of 156 multipliers. As of 2026-12-29, with the FT232H link and its 32 KB of input buffer (2026-12-30, with the start screen: 19,350 LUTs as synthesised, 19,460 flip-flops, 45 multipliers); before it, colour in perspective |
| Host interface | registers over USB serial at 3 Mbaud, or over the FT232H link at 14.8 MB/s (`command-stream.md`, `ft232h-link.md`) |
| Display | 640x480 at 60 Hz, DVI |

## 2. Limits

| ID | Limit | Value |
| --- | --- | --- |
| LIM-01 | Render target | 1 to 1024 pixels a side, anywhere in the memory (24-bit word address) |
| LIM-02 | Depth buffer | 76,800 words (320x240); a larger target has no depth beyond that many pixels |
| LIM-03 | Vertex position | x and y signed 12.4: -2048 to +2047.9375 pixels, 1/16 pixel steps |
| LIM-04 | Depth | 16 bits, 0 (near) to 65,535 (far) |
| LIM-05 | Colour at a vertex | 8 bits each of red, green, blue |
| LIM-06 | Texture coordinates | signed 16.16, in texels; in perspective within 2,048 texels of 0 (the library moves a repeating texture's there); clamped ones within 2,048 texels of 0 |
| LIM-07 | 1/w | 32 bits, not signed; 2**31 is the near plane; within a triangle the distances within a factor of 4,096 |
| LIM-08 | Vertex buffer | 256 vertices, 8-bit indices |
| LIM-09 | Texture size | 1 to 256 texels a side, powers of two, any two of them (256x1 to 1x256) |
| LIM-10 | Mip levels | all, down to 1x1: up to 9 |
| LIM-11 | Texture units | 1 |
| LIM-12 | Texture address | a multiple of 64 words |
| LIM-13 | Texture cache | 65,536 texels (1,024 blocks of 64), direct mapped. With two textures on (TEX-34): 512 blocks for each |
| LIM-14 | Fog table | 64 entries |
| LIM-15 | Alpha | 8 bits |

## 3. Render target and display

| ID | Item | Status | Notes |
| --- | --- | --- | --- |
| TGT-01 | Colour format RGB565 | **Done** | The only one. A memory word is a pixel |
| TGT-02 | Target of any size up to 1024x1024, at any address | **Done** | `RAST_DST_BASE`, `RAST_DST_SIZE` |
| TGT-03 | Display of a 320x240 surface, pixel-doubled to 640x480 | **Done** | |
| TGT-21 | A picture in the framebuffer after a reset, before any program has drawn | **Done** | Since 2026-12-30. The project's name, written from address 0 on in the first millisecond; `FB_CTRL` is 1 then, unless the PC has written it before. `hist/2026-12-30-start-screen.md` |
| TGT-04 | Display of a 640x480 surface | **Planned** | `plan.md` phase 7. Needs the depth buffer to grow with it (DEP-07) |
| TGT-05 | Double buffering, page flip at vertical blank | **Done** | `FB_BASE` takes effect at the next frame; which surfaces there are is the program's choice |
| TGT-06 | Frame counter for pacing | **Done** | system registers |
| TGT-07 | Colour clear | **Done** | by the 2D unit's FILL, not by the rasteriser |
| TGT-08 | Drawing into a texture (target in Morton order) | **Done** | `RAST_MODE` bit 8; RGB565 only |
| TGT-09 | Drawing into a texture with alpha | **Missing** | The written pixel has no alpha. Listed in `alpha.md` as not built |
| TGT-10 | Reading the target back | **Done** | through the memory registers, 150,000 words a second |
| TGT-11 | Clipping of pixels to the target | **Done** | Pixels outside are stepped over, not drawn |
| TGT-12 | Scissor rectangle | **Done** | `RAST_SCISSOR_MIN`, `RAST_SCISSOR_MAX`: left and top, and the first column and row beyond. No enable bit: 0, 0 to 1024, 1024 (the reset value) is everything. For triangles only: the depth clear and the 2D unit take no notice. A row outside costs 4 clocks, a pixel left of it 1, as off the target |
| TGT-13 | Colour write off (depth only) | **Done** | `RAST_DEPTH` bit 19 |
| TGT-14 | Write mask for each of red, green, blue | **No?** | Costs a read of every pixel |
| TGT-15 | Destination alpha | **No?** | The target has no bits for it |
| TGT-16 | 24- or 32-bit colour | **No?** | The memory's words are 16 bits; it would halve the fill rate |
| TGT-17 | Logic operations (XOR and such) | **No?** | |
| TGT-18 | Stipple pattern | **Missing** | Noted in `plan.md` as a cheap way to thin a surface out with no read |
| TGT-19 | Anti-aliasing (edges or multisample) | **No?** | |
| TGT-20 | Stencil buffer | **No?** | 75 more block RAMs at 320x240, or a narrower depth |

## 4. Depth buffer

| ID | Item | Status | Notes |
| --- | --- | --- | --- |
| DEP-01 | 16-bit depth, interpolated linearly on the screen (z, not w) | **Done** | 16.16 interpolant, upper half compared and stored |
| DEP-02 | Depth test on and off | **Done** | `RAST_MODE` bit 0 |
| DEP-03 | Depth write on and off | **Done** | `RAST_MODE` bit 1 |
| DEP-04 | Eight depth compare functions, never to always | **Done** | `RAST_DEPTH` bits 18:16 |
| DEP-05 | Depth clear value | **Done** | `RAST_DEPTH` bits 15:0 |
| DEP-06 | Fast clear | **Done** | 1,024 clocks for the whole buffer |
| DEP-07 | Depth for a 640x480 target | **Planned** | With phase 7. The buffer is 75 block RAMs now; four times that does not fit, so it moves to the SDRAM or drawing goes in bands |
| DEP-08 | Depth bias (polygon offset), constant term: a signed number of depth steps added to a triangle's depth | **Missing** | For decals and coplanar surfaces. The PC can move z per vertex meanwhile. The choices are below the table |
| DEP-12 | Depth bias, slope-scaled term: more bias the more steeply a triangle's depth changes across the screen | **Missing** | Added 2026-12-21. The larger of the two depth gradients, times a power of two: a shift, no multiplier |
| DEP-13 | Depth bias limits: a clamp on the total bias, and a stop at the ends of the depth range | **No?** | Added 2026-12-21. The clamp is Direct3D's alone. A stop at 0 and 65535 would be a compare a pixel on an interpolant made wider for it |
| DEP-14 | Depth bias switched separately for filled triangles, lines and points | **No?** | Added 2026-12-21. OpenGL's three enables. Only filled triangles are drawn, and a bias of 0 is "off" |
| DEP-09 | W buffer | **No?** | |
| DEP-10 | 24- or 32-bit depth | **No?** | |
| DEP-11 | A depth buffer for each target | **No?** | There is one; a program that draws into a texture clears it in between |

**Depth bias: the choices** (DEP-08, DEP-12; written down 2026-12-21, nothing built). The
graphics APIs give depth bias no modes: it is two numbers added together, `glPolygonOffset`'s
`units` and `factor`, Direct3D's `DepthBias` and `SlopeScaledDepthBias`.

| Choice | Taken | Instead of |
| --- | --- | --- |
| The terms | A constant term (DEP-08) and a slope-scaled term (DEP-12), added together | The constant term alone, which is too little for a surface seen nearly edge-on and too much for one seen face-on |
| The constant term's unit | One depth step, 1/65536 of the range; signed, 16 bits; negative is towards the eye | A fraction of a step: 16-bit depth has none to give |
| The slope | The larger of the depth gradient per pixel across and per row down, without its sign | Their sum, or the true length of the gradient (a square root) |
| The slope's factor | A power of two chosen by a few register bits, with its own sign; 0 is none | Any factor, which would be a multiplier in triangle setup |
| What is biased | The depth that is compared and the depth that is written, both | The compared depth alone |
| Where it is added | Once a triangle, to the depth's start value in triangle setup, where the gradients are made (`rast_attr_setup`). Nothing is added per pixel | A per-pixel adder |
| At the ends of the range | Nothing: a biased depth that leaves 0 to 65535 wraps round, as the interpolant does today. The program leaves room (DEP-13) | A stop at the ends, per pixel |
| What it applies to | Every triangle drawn while the register is not 0 | Enables by kind of primitive (DEP-14) |
| The register | One new register of the rasteriser, +0x74, and a capability bit in `RAST_CAPS` (CMD-05). Its fields are fixed when it is built | Bits of `RAST_DEPTH`, which has 12 free: fewer than the constant term's 16 and the factor's |

## 5. Geometry

| ID | Item | Status | Notes |
| --- | --- | --- | --- |
| GEO-01 | Triangles | **Done** | |
| GEO-02 | Triangle lists, strips, fans | **Done** | `RAST_PRIM` bits 1:0; indexed only |
| GEO-03 | Primitive restart | **Done** | bit 15 of an index, or a write to `RAST_PRIM` |
| GEO-04 | Indexed drawing from a vertex buffer | **Done** | 256 vertices, 8-bit indices; the index that completes a triangle draws it |
| GEO-05 | A triangle by itself, without the vertex buffer | **No** | Was there until 2026-12-30: `RAST_PARAM`, in the formats `unindexed` (three vertices) and `pc_setup` (all of setup done by the PC). Removed in version 3 of the registers: three vertices and three indices do the same (`draw-calls.md`, step 2) |
| GEO-06 | Points and lines | **No?** | Drawn by the program as thin triangles, as on the Voodoo |
| GEO-07 | Quads, polygons | **No?** | A fan does it. In the library `mesh.polygons` makes triangles of them, marked as one face |
| GEO-08 | Drawing a run of vertices without indices (`draw(first, count)`) | **Missing** | Every vertex of a run needs an index word today (`command-stream.md`, rough edge 3) |
| GEO-09 | More than 256 vertices, 16- and 32-bit indices | **Done**, in the library | A mesh of any size is cut into meshlets of 256 vertices, which share them (`draw-calls.md`, step 1) |
| GEO-10 | Sub-pixel positions, 4 bits | **Done** | |
| GEO-11 | Fill rule | **Done** | A pixel is drawn if its centre is inside; on a shared edge exactly one triangle draws it (left and top edges count as inside). Exact edges: no rounding that adds up |
| GEO-12 | Guard band | **Done** | Positions may be up to 2,047 pixels away; nothing off the target is drawn |
| GEO-13 | Back-face culling by winding on the screen, indexed triangles | **Done** | off, clockwise, counter-clockwise: `RAST_PRIM` bits 3:2. Strips and fans counted rightly. A culled triangle ends ten clocks into edge setup |
| GEO-14 | The same for triangles sent on `RAST_PARAM` | **No** | Gone with `RAST_PARAM` on 2026-12-30. The library's culling of whole meshes is before that, in `gpu_pass.py` |
| GEO-15 | The same in the FPGA for `RAST_PARAM` | **No** | Decided 2026-12-21; since 2026-12-30 there is no `RAST_PARAM` |
| GEO-16 | Degenerate and empty triangles rejected | **Done** | on one line, or covering no row's centre: nothing drawn, not counted |
| GEO-17 | Triangle setup in the FPGA: edges and attribute gradients | **Done** | For every triangle. About 310 clocks for an indexed triangle with everything on |
| GEO-18 | Mip level selection entirely in the FPGA | **Done** | Triangle setup works out the triangle LOD from the texture coordinates at the vertices (`rtl/rast/rast_triangle_lod.sv`, 114 clocks beside edge setup), and the FPGA adjusts it for each pixel's distance. Same as the PC's word for 97 % of triangles, never more than 2/16 of a level off in about 33,000. `RAST_TEX_LOD`: LOD bias, fixed level. For the first texture. `triangle-lod.md` |
| GEO-19 | Clipping against the near plane and the view volume | **No** | The PC's, as on every unit of this class (`vertex-buffer.md`). `raster.py` does not do it either: the program keeps triangles beyond the near plane. `sw/host/gpu.py` on top of it does (2026-12-29, `graphics-api.md`), for all polygons of a pass at once |
| GEO-20 | Viewport transform | **No** | Vertices arrive in pixels |
| GEO-21 | Transform and lighting | **No** | `plan.md`: setup class, not a T&L unit |

## 6. Vertex attributes

| ID | Attribute | Format | Across a triangle | Status |
| --- | --- | --- | --- | --- |
| ATT-01 | Position x, y | signed 12.4 pixels | | **Done** |
| ATT-02 | Depth z | 16 bits | linear on the screen | **Done** |
| ATT-03 | Colour red, green, blue | 8 bits each | linear on the screen (as on the Voodoo), or in perspective: ATT-07 | **Done** |
| ATT-04 | Texture coordinates u, v | signed 16.16 texels | perspective correct with 1/w, else linear on the screen | **Done** |
| ATT-05 | 1/w | 32 bits | linear on the screen; divides u and v per pixel | **Done** |
| ATT-06 | Alpha | | | **Done**, on the board 2026-12-22. `RAST_MODE` bit 12. 8 bits, linear on the screen, with shading only; no word more in a vertex. `vertex-alpha.md` |
| ATT-07 | Perspective-correct colour and alpha | 8 bits each | through the per-pixel division like u and v | **Done**, on the board 2026-12-22. An option, off at first: `RAST_MODE` bit 14, with shading and perspective, for indexed triangles, with or without texture (VTX-11). No clock a pixel more; 12 clocks of setup a triangle more, 18 with alpha, and without texture 35 or 41 and one for each bit that 1/w is moved. `perspective-colour.md` |
| ATT-08 | Specular colour (added after the texture) | | | **No?** |
| ATT-09 | Fog amount per vertex | | | **No?** Fog is by depth, per pixel |
| ATT-10 | Second set of texture coordinates u2, v2 | signed 16.16 texels | as u and v, with the same 1/w | **Done** (2026-12-22): for light maps and other mixes, `two-textures.md` |

**Vertex combinations.** Which attributes a vertex has follows from the render state, not from
a vertex format of its own:

| ID | Shading | Texture | Perspective | A vertex has | Words |
| --- | --- | --- | --- | --- | --- |
| VTX-01 | off | off | | x, y, z | 3 |
| VTX-02 | on | off | | x, y, z, colour | 5 |
| VTX-03 | off | on | off | x, y, z, u, v | 7 |
| VTX-04 | on | on | off | x, y, z, colour, u, v | 9 |
| VTX-05 | off | on | on | x, y, z, u, v, 1/w | 9 |
| VTX-06 | on | on | on | x, y, z, colour, u, v, 1/w | 11 |
| VTX-07 | off | two | off | x, y, z, u, v, u2, v2 | 11 |
| VTX-08 | on | two | off | x, y, z, colour, u, v, u2, v2 | 13 |
| VTX-09 | off | two | on | x, y, z, u, v, 1/w, u2, v2 | 13 |
| VTX-10 | on | two | on | x, y, z, colour, u, v, 1/w, u2, v2 | 15 |
| VTX-11 | on | off | on, with colour in perspective (ATT-07) | x, y, z, colour, 1/w | 7 |

All eleven are **Done**, VTX-07 to VTX-10 with ATT-10 and VTX-11 with ATT-07. Without shading every pixel has the constant colour `RAST_COLOR`.
Perspective has an effect only with texture, but for VTX-11.

| ID | Item | Status | Notes |
| --- | --- | --- | --- |
| SHD-01 | Gouraud shading | **Done** | `RAST_MODE` bit 2 |
| SHD-02 | Flat shading, one colour for many triangles | **Done** | `RAST_COLOR` |
| SHD-03 | Flat shading, a colour for each triangle of a mesh | **Missing** | Needs a state write per triangle today (7 bytes), or shading on with three equal colours. A "colour of the first vertex" bit would do it |
| SHD-04 | A vertex format that is stated, not implied | **Missing** | Nothing checks that the mode at loading and the mode at drawing agree (`command-stream.md`, rough edge 1) |

## 7. Texturing

| ID | Item | Status | Notes |
| --- | --- | --- | --- |
| TEX-01 | One texture unit | **Done** | |
| TEX-02 | Two textures a pixel, through the one texture unit | **Done** | For light maps, glows, detail: `two-textures.md`, designed 2026-12-21; on the board 2026-12-22. A pixel visits the unit twice; mip levels for the second texture are TEX-36. Until that date this line read "two or more texture units"; those are TEX-33 now. Meanwhile a light map is a second pass with the multiplying blend mode (BLD-10) |
| TEX-33 | A second texture unit, working in the same clock | **No?** | Added 2026-12-21, split off from TEX-02. One clock a pixel in place of two; clocks are not what is short. It could follow TEX-02 with the same registers and vertices |
| TEX-03 | Sizes 1 to 256 a side, powers of two, not only square | **Done** | `RAST_TEX_SIZE` |
| TEX-04 | Sizes above 256 | **No?** | The per-pixel division gives 8 bits of texel |
| TEX-05 | Sizes that are not powers of two | **No?** | `sw/host/gpu.py` resizes such a texture, and one above 256 (TEX-04): 1 to 5 of 130 to 190 in a level of Quake 2 |
| TEX-06 | Texel format RGB565 | **Done** | |
| TEX-07 | Texel format ARGB1555 | **Done** | |
| TEX-08 | Texel format ARGB4444 | **Done** | |
| TEX-09 | 8-bit formats: palette, intensity, alpha with intensity | **No?** | Would halve texture memory and traffic; a second texel path |
| TEX-10 | Compressed formats | **No?** | |
| TEX-11 | Addressing: repeat | **Done** | The default |
| TEX-12 | Addressing: clamp to edge | **Done** | `RAST_TEX_SIZE` bit 11 for u, bit 12 for v, so a texture can repeat one way and stop the other. Per mip level; with bilinear filtering no texel of the opposite edge is mixed in |
| TEX-13 | Addressing: mirror | **No?** | |
| TEX-14 | Border colour | **No?** | |
| TEX-15 | Nearest filter | **Done** | |
| TEX-16 | Bilinear filter | **Done** | `RAST_MODE` bit 5; weights in sixteenths |
| TEX-17 | Separate filters for enlarging and for reducing | **Missing** | One bit serves both |
| TEX-18 | Mip levels, the level chosen per pixel | **Done** | `RAST_MODE` bit 7, `RAST_TEX_SIZE` bit 8. From 1/w per pixel plus the triangle LOD (GEO-18) |
| TEX-19 | Trilinear filter | **Done** | `RAST_MODE` bit 10; two clocks a pixel |
| TEX-20 | LOD bias, a forced level | **Done** | `RAST_TEX_LOD` (+0x80), in sixteenths of a level, for each of the two textures. A forced level holds in perspective too |
| TEX-21 | LOD kept within the levels there are | **Done** | |
| TEX-22 | Anisotropic filter | **No?** | The PC's library makes up for a part of it with TEX-20: a sharper level for surfaces seen obliquely (`hist/2026-12-29-oblique-walls.md`) |
| TEX-23 | Perspective correction per pixel | **Done** | `RAST_MODE` bit 6; one division a pixel, within 1/16 texel |
| TEX-24 | Colour combine: texture times colour (modulate) | **Done** | What it is after a reset. With a white colour it is "replace". The others: TEX-26 |
| TEX-25 | Alpha combine: constant alpha times the texture's | **Done** | |
| TEX-26 | Other combines of the texture with the colour: modulate 2x, add, add signed, decal by the texture's alpha | **Done** | On the board 2026-12-22: the colour combine mode, a new register `RAST_COMBINE`, part 2 of `vertex-alpha.md` |
| TEX-27 | Colour key on a texture | **No?** | ARGB1555 with the alpha test does it |
| TEX-28 | Textures in the SDRAM, in Morton order, mip levels behind | **Done** | |
| TEX-29 | Upload | **Done** | Block write to `MEM_DATA`, 150,000 words a second |
| TEX-30 | Mip levels made | **Done** | By the library on the PC |
| TEX-31 | Texture cache, flushed by command after a change | **Done** | `RAST_CTRL` bit 1 |
| TEX-34 | Texture cache split in two halves, one for each texture, while two are on | **Done** | Added 2026-12-21, with TEX-02; on the board 2026-12-22. No block RAM more; one texture still has all of it. Measured on the model against a shared cache: `two-textures.md` |
| TEX-35 | Two textures combined: modulate, modulate 2x, add, add signed | **Done** | Added 2026-12-21, with TEX-02; the two sums the same day; on the board 2026-12-22. A mix by an alpha is not in it: TEX-37 |
| TEX-37 | Two textures mixed by an alpha: the vertices' or the second texture's | **Done** | Added 2026-12-22, part 3 of `vertex-alpha.md`; on the board the same day. For one ground turning into another, and decals. Needs ATT-06 |
| TEX-36 | Mip levels for the second texture | **Done** | Added 2026-12-22, on the board the same day. For detail textures, which are drawn small nearly everywhere; light maps do not need them. Its own triangle LOD (a second unit), LOD bias, fixed level and trilinear filtering. `second-texture-mip-levels.md` |
| TEX-32 | Cube maps, 3D textures, projected textures, bump maps | **No?** | |

## 8. Fog

| ID | Item | Status | Notes |
| --- | --- | --- | --- |
| FOG-01 | Fog per pixel from a table of 64 amounts by depth | **Done** | `RAST_MODE` bit 9, `RAST_FOG_TABLE`; between entries the amount goes evenly |
| FOG-02 | Fog colour | **Done** | `RAST_FOG_COLOR` |
| FOG-03 | Linear, exponential and any other curve | **Done** | The PC fills the table |
| FOG-04 | Fog by distance (w), not by depth | **No?** | With z it thins out towards the far plane as z does |
| FOG-05 | Fog amount per vertex | **No?** | |

## 9. Tests and blending

What happens to a pixel, in order: inside the target; texture; combine with the colour; fog;
alpha test and depth test; depth write; blend; dither; write.

| ID | Item | Status | Notes |
| --- | --- | --- | --- |
| BLD-01 | Alpha test, eight compare functions, 8-bit reference value | **Done** | `RAST_ALPHA_TEST`. A pixel that fails writes neither colour nor depth |
| BLD-02 | Depth test | **Done** | section 4 |
| BLD-03 | Stencil test | **No?** | TGT-20 |
| BLD-04 | Blending off | **Done** | 1.11 clocks a pixel |
| BLD-05 | Alpha blending: the pixel's alpha of it over what is there | **Done** | `RAST_BLEND` bit 8; 2.59 clocks a pixel |
| BLD-06 | Additive blending: the pixel's alpha of it added | **Done** | `RAST_BLEND` bits 10:9 = 1; stops at white |
| BLD-07 | Alpha from: a constant | **Done** | `RAST_BLEND` bits 7:0 |
| BLD-08 | Alpha from: the texture | **Done** | A texel format with alpha (TEX-07, TEX-08); TEX-25 |
| BLD-09 | Alpha from: the vertices | **Done** | ATT-06, on the board 2026-12-22. A factor beside the constant alpha and the texture's |
| BLD-10 | Blend mode: multiplying (what is there times the pixel) | **Done** | `RAST_BLEND` bits 10:9 = 2. For light maps and shadows; the alpha is not used. In fog the second pass wants a white fog colour |
| BLD-16 | Blend mode: premultiplied alpha (the pixel, plus what is there times the rest of its alpha) | **Done** | `RAST_BLEND` bits 10:9 = 3. The library multiplies a texture's colours by their alpha (`Textures.add(premultiplied=True)`). A pixel drawn in this mode is not put in fog (decided 2026-12-21) |
| BLD-11 | Configurable blend factors: a source factor and a destination factor, each chosen from a list | **Missing** | The general form (`glBlendFunc`). It needs two multipliers a colour part where the four blend modes need one. Only if something wants a combination that no blend mode gives |
| BLD-12 | Subtractive blending | **No?** | |
| BLD-13 | Blending with destination alpha | **No?** | TGT-15 |
| BLD-14 | Sorting of translucent triangles | **No** | The program's business (`alpha.md`) |
| BLD-15 | Ordered dithering, 4x4 | **Done** | `RAST_MODE` bit 3; also on blended pixels |

## 10. 2D unit

| ID | Item | Status | Notes |
| --- | --- | --- | --- |
| BLT-01 | Fill a rectangle | **Done** | |
| BLT-02 | Outline a rectangle | **Done** | |
| BLT-03 | Copy a rectangle between surfaces, with a key colour | **Done** | Clipped to the destination |
| BLT-04 | Stretched copies, lines, text, raster operations | **No?** | A textured triangle pair does the first |

## 11. Commands, state and status

| ID | Item | Status | Notes |
| --- | --- | --- | --- |
| CMD-01 | State as registers, readable | **Done** | |
| CMD-02 | Commands sent back to back without polling | **Done** | A write waits for what it depends on: a vertex for primitive assembly, an index for triangle setup, the state for everything before it |
| CMD-03 | Busy bit | **Done** | `RAST_CTRL` bit 0 |
| CMD-04 | Counters: triangles, pixels, pixels written, texture blocks fetched, busy clocks, cache clocks | **Done** | `RAST_TRIANGLES` and on |
| CMD-05 | Capability and version register | **Done** | `RAST_CAPS`: the version of what the registers mean (3 since 2026-12-30: 1/w is a floating point number, and there is no `RAST_PARAM` and no `RAST_MODE` bit 11 any more; the library refuses another version) and a bit for each capability a design might lack (fifteen so far); `RAST_LIMITS` and `RAST_DEPTH_WORDS`: the sizes of section 2 as this bitstream has them (LIM-02, LIM-08, LIM-09, LIM-12, LIM-13). Read only. The library reads them (`capabilities(link)`, `raster.py caps`) and writes nothing; a design from before the registers reads 0 and is asked the old way, by trying. The system's `ID` (`0x56470001`) stays what it was: "this is the design" |
| CMD-06 | Several state items in one command | **Missing** | 7 bytes an item (`command-stream.md`, rough edge 5) |
| CMD-07 | Packets, a command FIFO, display lists in the SDRAM | **Missing** | The link and the drawing overlap without it since 2026-12-29, for up to 34 KB behind the FT232H (`rtl/common/fifo_deep.sv`, `hist/2026-12-29-sky-and-input-buffer.md`). Notes in `command-stream.md`; nothing decided |
| CMD-08 | A faster link than 3 Mbaud | **Done** | `ft232h-link.md`: an FT232H breakout in synchronous FIFO mode, beside the serial line, `--link ft245`. 12.9 MB/s into the SDRAM; 120,000 to 216,000 indexed triangles a second against 15,000 to 50,000, with the FPGA busy 62 to 81 % of the time. System register `LINKS` says whether a design has it |
| CMD-09 | Compatibility with Glide's registers | **No** | `plan.md`: a possible later project, not a goal |

## 12. Speed, as measured on the board

| ID | | |
| --- | --- | --- |
| SPD-01 | Pixels, opaque | 1.11 clocks a pixel: 75 million a second |
| SPD-02 | Pixels, blended | 2.59 clocks a pixel: 32 million a second |
| SPD-03 | Pixels, trilinear | 2 clocks a pixel before blending |
| SPD-04 | Setup of an indexed triangle, depth only / everything on | about 200 / 310 clocks |
| SPD-05 | Triangles a second over the link, indexed strips, depth only | 50,013 over the serial line (the FPGA busy 18 % of the time); 385,700 over the FT232H link (busy 92 %; 245,200 before SPD-09) |
| SPD-06 | The same with shading, texture, perspective, mip levels | 19,500 over the serial line (busy 10 %); 234,600 over the FT232H link (busy 81 %), as lists 224,900 (163,600 both before SPD-09) |
| SPD-07 | Demo, 104 triangles and 110,100 pixels a frame | 3.30 ms busy a frame at 60 frames a second (with the shadows, BLD-10) |

| ID | Item | Status | Notes |
| --- | --- | --- | --- |
| SPD-08 | 10,000 triangles a frame | **Planned** | Proposal `goal-10k-tris.md`; open there: 60 or 30 frames a second |
| SPD-09 | Setup that overlaps drawing | **Done** | Since 2026-12-29: the next triangle's vertices are taken and it is set up while one is drawn. A change of state still waits for everything before it. `hist/2026-12-29-setup-overlaps-drawing.md` |
| SPD-10 | More than one pixel a clock | **Planned** | `plan.md` phase 7 |
| SPD-11 | A culled triangle dropped as soon as its winding is known | **Done** | Ten clocks into edge setup: 39 clocks a culled triangle with depth only, measured on the board (about 180 before) |
| SPD-14 | Triangle setup in two stages | **Done** | Since 2026-12-30: a triangle's vertices are assembled while the one before it is in edge and attribute setup. Small triangles in a row take 143 clocks each with depth only and 196 with everything on (173 and 336 before). `hist/2026-12-30-setup-in-two-stages.md` |
| SPD-13 | Depth test before the texture | **Done** | Added 2026-12-29, on the board the same day. A hidden pixel costs one clock at most and fetches no texels, whatever the pixel would have taken; also with the alpha test, since the depth is still written at the end. `hist/2026-12-29-depth-test-first.md` |
| SPD-15 | The PC prepares the next frame while the FPGA draws this one | **Done** | Since 2026-12-30, in the library only (`Device.present`), for frames that would otherwise be late. The Quake ride: 57.1 to 59.3 frames a second, 93% to 98% on time, the lag no longer. `hist/2026-12-30-frames-side-by-side.md` |
| SPD-12 | A culled triangle found before primitive assembly's perspective work | **Planned** | Part of the same proposal. A culled triangle in perspective still pays primitive assembly's products: 98 clocks with everything on. Postponed by the user, 2026-12-30: the library culls on the PC, so no workload has a triangle for it. Triangles that face the viewer and cover no pixel are the larger matter, 6 to 49% of those sent; whether the PC or the FPGA takes them out is open. `hist/2026-12-30-triangles-without-pixels.md` |

## 13. The checklist in short

**Done:** RGB565 targets up to 1024x1024, page flip, render to texture; 16-bit depth with
eight functions, write switch, clear value, depth only; indexed lists, strips and fans with
restart, culling in every submission format, single triangles, setup in the FPGA, sub-pixel
positions, guard band; Gouraud and constant colour, alpha at the vertices, both linear or in perspective; one texture of up to 256x256 in three
formats, repeat, nearest, bilinear, mip levels, trilinear, perspective correction; table fog;
alpha test; a second texture with mip levels of its own, multiplied with the first, added or mixed by an alpha; five ways to combine a texture with the vertex colour; four blend modes (alpha, additive, multiplying, premultiplied alpha); dithering; 2D fill, box and copy; counters; a
scissor rectangle; the depth test before the texture; clamp addressing for each of u and v; a capability and version register; a link of 14.8 MB/s beside the serial line.

**Planned:** 640x480 with its depth buffer (TGT-04, DEP-07); 10,000 triangles a
frame (SPD-08); more pixels a clock (SPD-10).

**Postponed:** culled and empty triangles taken out earlier (SPD-12).

**Missing**, in the order proposed for the plan:

1. BLD-11: configurable blend factors, only if something needs a combination that none of
   the four blend modes gives.
2. (TEX-26, the colour combine mode, is done since 2026-12-22.)
3. DEP-08, DEP-12: depth bias, its constant and its slope-scaled term (the choices are in
   section 4).
4. TEX-17: separate filters for enlarging and reducing.
5. SHD-03, SHD-04, GEO-08: flat shading from the first vertex; a stated vertex format;
   `draw(first, count)`.
6. TGT-09, TGT-18: drawing into a texture with alpha; the stipple pattern.
7. CMD-06, CMD-07: several state items in a command; packets
   and a command FIFO. These depend on the link and on `goal-10k-tris.md`.

**No, decided:** transform and lighting (GEO-21), viewport transform (GEO-20), clipping to
the view volume (GEO-19), sorting of translucent triangles (BLD-14), Glide register
compatibility (CMD-09), culling in the FPGA for triangles sent one by one (GEO-15: the
library does it).

**No?, proposed here and for you to confirm or move:**

| Area | References | What |
| --- | --- | --- |
| Target | TGT-14, TGT-15, TGT-16, TGT-17, TGT-19, TGT-20 | colour write masks; destination alpha; 24- or 32-bit colour; logic operations; anti-aliasing; stencil (with BLD-03, BLD-13) |
| Depth | DEP-09, DEP-10, DEP-11, DEP-13, DEP-14 | a W buffer; 24- or 32-bit depth; a depth buffer for each target; limits on the depth bias; depth bias by kind of primitive |
| Geometry | GEO-06, GEO-07 | points and lines; quads and polygons |
| Attributes | ATT-08, ATT-09 | specular colour; fog amount per vertex (with FOG-05) |
| Texturing | TEX-33, TEX-04, TEX-05, TEX-09, TEX-10, TEX-13, TEX-14, TEX-22, TEX-27, TEX-32 | a second texture unit; textures above 256 or not powers of two; 8-bit and compressed texel formats; mirror addressing and border colour; anisotropic filtering; texture colour key; cube, 3D, projected and bump maps |
| Fog | FOG-04 | fog by distance |
| Blending | BLD-12 | subtractive blending |
| 2D unit | BLT-04 | stretched copies, lines, text and raster operations |

## 14. Known defects and rough edges

Things that are wrong or awkward in what is built, as distinct from things that are not
built. Collected on 2026-12-21 from the documents named in the last column; DEF-01 to DEF-06
are the open findings of the review of 2026-12-19 and have not been looked at again since.
None of them is reached by the library, the demos or the checks as they are.

| ID | Defect | Status | Where, and what would fix it |
| --- | --- | --- | --- |
| DEF-01 | A memory block of more than 4,000 bytes sent right after one drawing command that runs longer than about 13.7 ms overflows the input FIFO | **Open** | `review-2026-12-19.md`. Needs a fill or copy of 1024x1024; nothing in the repository does that |
| DEF-02 | Two `Raster` or `Gfx` objects on one link, or a board reset under a living object: the PC's copy of the registers is out of step and a changed value is not sent again | **Open** | `review-2026-12-19.md`. Keep the copy on the link, or a call that forgets it |
| DEF-03 | A lost byte inside a block write derails the command stream until a pause of 100 ms; false writes can reach any register | **Open** | `review-2026-12-19.md`. Read `STATUS` at a demo's end and on a link error. A packet layer (CMD-07) would bound it |
| DEF-04 | A byte with a bad stop bit is dropped without a flag | **Open** | `review-2026-12-19.md`. One more sticky bit in `STATUS` |
| DEF-05 | Many long 2D copies inside one window of 4,000 bytes take more than the reply's time limit of a second: "no reply" with nothing wrong | **Open** | `review-2026-12-19.md` |
| DEF-06 | An edge at x = -32768 walked to the left: the hardware draws a row from the right, the model nothing | **Open** | `review-2026-12-19.md`. Only the `pc_setup` format, which is obsolete, can say it, and the library does not |
| DEF-07 | Flow control is by replies: every 4,000 bytes the PC waits for a read to come back | **Open** | On the serial line only. Over the FT232H link (CMD-08) the PC's write waits by itself and nothing is counted |
| DEF-08 | A filtered pixel at a clamped edge (TEX-12) still reads the texel of the opposite edge, with a weight of 0: on textures above 8x8 a cache block can be fetched for nothing | **Open** | `hist/2026-12-21-scissor-and-clamp.md`. Not measured. Two more bits through the pixel queue would stop the neighbour at the edge |
| DEF-09 | A target of more than 76,800 pixels has no depth beyond that many (LIM-02): pixels there are drawn as if the depth test were off, and nothing says so | **Open** | The model does the same, so it is defined. Since CMD-05 a program can read the buffer's size (`RAST_DEPTH_WORDS`); the library does not yet hold a target against it. Goes with DEP-07 |
| DEF-10 | The index stream is not only indices: with texture and mip levels on, a triangle LOD word follows each index that completes a triangle, so its layout depends on the mode | **Fixed** | 2026-12-22, by GEO-18: triangle setup makes that number |
| DEF-11 | What a triangle covers left or right of the target costs a clock a pixel (TGT-12), which a scene with walls beside the eye has much of: a corridor clipped at the near plane only took 527,000 clocks for 76,800 pixels, and 149,000 clipped to the view | **Open** | `two-textures.md`, "The reference, measured". The program clips to the view's sides meanwhile (`sw/host/corridor.py`). In the FPGA the interpolants would have to jump to the target's edge: a product for each |
| DEF-12 | An indexed triangle drawn with `RAST_MODE` bit 11 off (a program that sends its other triangles as `pc_setup`) had level 0 for the second texture, whatever its size on the screen: since TEX-36 | **Fixed** | 2026-12-22, with ATT-06: found by reading, because vertex alpha needed the same question answered. An indexed triangle goes through triangle setup whatever bit 11 says. A test of its own, which fails on the design before |
| DEF-13 | A program stopped with Ctrl-C in the middle of an upload over the FT232H link can leave up to about 540 bytes that reach the FPGA when the link is opened next, and are read as commands there: a false write to any register is possible | **Open** | Seen twice in the first 28 stops, not once in 248 more; purging more often made no difference that could be measured. `hist/2026-12-28-ft245-link-in-the-main-design.md`. A packet layer (CMD-07) would bound it |
| DEF-14 | In perspective a filtered texture is up to a sixteenth of a texel off, always to the same side: the quotient ends just below the exact place, and is then cut to sixteenths. Seen where a surface faces the viewer with a pixel a texel, as text or a picture would: up to 6 of 63 steps between texels of random colours | **Fixed** | Found and fixed 2026-12-30, there since the first perspective; `hist/2026-12-30-whole-sixteenths.md`. The proposal, a small constant before the place is cut, was measured and is not enough: S and T were cut to 18 bits before the product, which loses up to a sixteenth by itself. Now 22 bits and a constant. Whole sixteenths come out right up to 256 texels from the texture's corner (all but one in 25,000), from there to 512 in 98.8 of 100 cases, and to 1,024 in 88 of 100; beyond that the reciprocal's 16 bits are what limits it. A facing surface is exact up to 32 pixels a texel; at 64, 3% of the pixels have the texel beside theirs without filtering. Without perspective nothing has changed |

The review's list of where a fault could hide with every test passing (verification gaps,
not defects) is in `review-2026-12-19.md` and has no references here yet.
