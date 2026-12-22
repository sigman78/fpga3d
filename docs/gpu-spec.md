# Graphics unit specification and checklist

*Written 2026-12-21 from the design as it is on `main` (commit fdf20d7). It lists what the
graphics unit can do, item by item, the way a graphics API's capability list does, and gives
each item a status. It is the place to decide what comes next from, in place of adding
features one at a time.*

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
| Size | about 21,700 LUTs, 13,000 flip-flops, 156 of 208 block RAMs, 32 of 156 multipliers |
| Host interface | registers over USB serial at 3 Mbaud (`command-stream.md`) |
| Display | 640x480 at 60 Hz, DVI |

## 2. Limits

| Limit | Value |
| --- | --- |
| Render target | 1 to 1024 pixels a side, anywhere in the memory (24-bit word address) |
| Depth buffer | 76,800 words (320x240); a larger target has no depth beyond that many pixels |
| Vertex position | x and y signed 12.4: -2048 to +2047.9375 pixels, 1/16 pixel steps |
| Depth | 16 bits, 0 (near) to 65,535 (far) |
| Colour at a vertex | 8 bits each of red, green, blue |
| Texture coordinates | signed 16.16, in texels; in perspective within 2,048 texels of 0 (the library moves a repeating texture's there); clamped ones within 2,048 texels of 0 |
| 1/w | 32 bits, not signed; 2**31 is the near plane; within a triangle the distances within a factor of 4,096 |
| Vertex buffer | 256 vertices, 8-bit indices |
| Texture size | 1 to 256 texels a side, powers of two, any two of them (256x1 to 1x256) |
| Mip levels | all, down to 1x1: up to 9 |
| Texture units | 1 |
| Texture address | a multiple of 64 words |
| Texture cache | 65,536 texels (1,024 blocks of 64), direct mapped |
| Fog table | 64 entries |
| Alpha | 8 bits |

## 3. Render target and display

| Item | Status | Notes |
| --- | --- | --- |
| Colour format RGB565 | **Done** | The only one. A memory word is a pixel |
| Target of any size up to 1024x1024, at any address | **Done** | `RAST_DST_BASE`, `RAST_DST_SIZE` |
| Display of a 320x240 surface, pixel-doubled to 640x480 | **Done** | |
| Display of a 640x480 surface | **Planned** | `plan.md` phase 7. Needs the depth buffer to grow with it (section 4) |
| Double buffering, page flip at vertical blank | **Done** | `FB_BASE` takes effect at the next frame; which surfaces there are is the program's choice |
| Frame counter for pacing | **Done** | system registers |
| Colour clear | **Done** | by the 2D unit's FILL, not by the rasteriser |
| Drawing into a texture (target in Morton order) | **Done** | `RAST_MODE` bit 8; RGB565 only |
| Drawing into a texture with alpha | **Missing** | The written pixel has no alpha. Listed in `alpha.md` as not built |
| Reading the target back | **Done** | through the memory registers, 150,000 words a second |
| Clipping of pixels to the target | **Done** | Pixels outside are stepped over, not drawn |
| Scissor rectangle | **Done** | `RAST_SCISSOR_MIN`, `RAST_SCISSOR_MAX`: left and top, and the first column and row beyond. No enable bit: 0, 0 to 1024, 1024 (the reset value) is everything. For triangles only: the depth clear and the 2D unit take no notice. A row outside costs 4 clocks, a pixel left of it 1, as off the target |
| Colour write off (depth only) | **Done** | `RAST_DEPTH` bit 19 |
| Write mask for each of red, green, blue | **No?** | Costs a read of every pixel |
| Destination alpha | **No?** | The target has no bits for it |
| 24- or 32-bit colour | **No?** | The memory's words are 16 bits; it would halve the fill rate |
| Logic operations (XOR and such) | **No?** | |
| Stipple pattern | **Missing** | Noted in `plan.md` as a cheap way to thin a surface out with no read |
| Anti-aliasing (edges or multisample) | **No?** | |
| Stencil buffer | **No?** | 75 more block RAMs at 320x240, or a narrower depth |

## 4. Depth buffer

| Item | Status | Notes |
| --- | --- | --- |
| 16-bit depth, interpolated linearly on the screen (z, not w) | **Done** | 16.16 interpolant, upper half compared and stored |
| Depth test on and off | **Done** | `RAST_MODE` bit 0 |
| Depth write on and off | **Done** | `RAST_MODE` bit 1 |
| Eight depth compare functions, never to always | **Done** | `RAST_DEPTH` bits 18:16 |
| Depth clear value | **Done** | `RAST_DEPTH` bits 15:0 |
| Fast clear | **Done** | 1,024 clocks for the whole buffer |
| Depth for a 640x480 target | **Planned** | With phase 7. The buffer is 75 block RAMs now; four times that does not fit, so it moves to the SDRAM or drawing goes in bands |
| Depth bias (polygon offset) | **Missing** | For decals and coplanar surfaces. The PC can move z per vertex meanwhile |
| W buffer | **No?** | |
| 24- or 32-bit depth | **No?** | |
| A depth buffer for each target | **No?** | There is one; a program that draws into a texture clears it in between |

## 5. Geometry

| Item | Status | Notes |
| --- | --- | --- |
| Triangles | **Done** | |
| Triangle lists, strips, fans | **Done** | `RAST_PRIM` bits 1:0; indexed only |
| Primitive restart | **Done** | bit 15 of an index, or a write to `RAST_PRIM` |
| Indexed drawing from a vertex buffer | **Done** | 256 vertices, 8-bit indices; the index that completes a triangle draws it |
| A triangle by itself, without the vertex buffer | **Done** | three formats on `RAST_PARAM`: `vertices`, `positions` (with gradients), `gradients` (all of setup done by the PC) |
| Points and lines | **No?** | Drawn by the program as thin triangles, as on the Voodoo |
| Quads, polygons | **No?** | A fan does it |
| Drawing a run of vertices without indices (`draw(first, count)`) | **Missing** | Every vertex of a run needs an index word today (`command-stream.md`, rough edge 3) |
| More than 256 vertices, 16-bit indices | **Missing** | A mesh is cut into batches by the PC. Tied to where the vertex buffer lives (`vertex-buffer.md`) |
| Sub-pixel positions, 4 bits | **Done** | |
| Fill rule | **Done** | A pixel is drawn if its centre is inside; on a shared edge exactly one triangle draws it (left and top edges count as inside). Exact edges: no rounding that adds up |
| Guard band | **Done** | Positions may be up to 2,047 pixels away; nothing off the target is drawn |
| Back-face culling by winding on the screen, indexed triangles | **Done** | off, clockwise, counter-clockwise: `RAST_PRIM` bits 3:2. Strips and fans counted rightly. A culled triangle ends ten clocks into edge setup |
| The same for triangles sent on `RAST_PARAM` | **Done**, in the library | `triangle(cull=)`, by the same rule (the sign of the area), in every format. Such a triangle reaches the FPGA with its vertices sorted from top to bottom, so only the PC knows its winding; and a culled one is not sent, which saves the link |
| The same in the FPGA for `RAST_PARAM` | **No** | Decided 2026-12-21: it would take a state write per triangle to say the winding |
| Degenerate and empty triangles rejected | **Done** | on one line, or covering no row's centre: nothing drawn, not counted |
| Triangle setup in the FPGA: edges and attribute gradients | **Done** | about 310 clocks for an indexed triangle with everything on |
| LOD base worked out in the FPGA | **Missing** | The PC sends one word a triangle with texture and mip levels on. It makes the index stream's layout depend on the mode |
| Clipping against the near plane and the view volume | **No** | The PC's, as on every unit of this class (`vertex-buffer.md`). The library does not do it either: the program keeps triangles beyond the near plane |
| Viewport transform | **No** | Vertices arrive in pixels |
| Transform and lighting | **No** | `plan.md`: setup class, not a T&L unit |

## 6. Vertex attributes

| Attribute | Format | Across a triangle | Status |
| --- | --- | --- | --- |
| Position x, y | signed 12.4 pixels | | **Done** |
| Depth z | 16 bits | linear on the screen | **Done** |
| Colour red, green, blue | 8 bits each | linear on the screen, not perspective correct (as on the Voodoo) | **Done** |
| Texture coordinates u, v | signed 16.16 texels | perspective correct with 1/w, else linear on the screen | **Done** |
| 1/w | 32 bits | linear on the screen; divides u and v per pixel | **Done** |
| Alpha | | | **Planned**: postponed on 2026-12-21, goes with the setup work of `goal-10k-tris.md` |
| Perspective-correct colour | | | **Planned**, for later, with vertex alpha (decided 2026-12-21): colour through the per-pixel division like u and v. Three more multiplier blocks, no clocks a pixel, 30 to 55 clocks of setup more; 1/w then goes with perspective, not with texture, a seventh vertex combination |
| Specular colour (added after the texture) | | | **No?** |
| Fog amount per vertex | | | **No?** Fog is by depth, per pixel |
| Second set of texture coordinates | | | **No?** One texture unit |

**Vertex combinations.** Which attributes a vertex has follows from the render state, not from
a vertex format of its own:

| Shading | Texture | Perspective | A vertex has | Words |
| --- | --- | --- | --- | --- |
| off | off | | x, y, z | 3 |
| on | off | | x, y, z, colour | 5 |
| off | on | off | x, y, z, u, v | 7 |
| on | on | off | x, y, z, colour, u, v | 9 |
| off | on | on | x, y, z, u, v, 1/w | 9 |
| on | on | on | x, y, z, colour, u, v, 1/w | 11 |

All six are **Done**. Without shading every pixel has the constant colour `RAST_COLOR`.
Perspective has an effect only with texture.

| Item | Status | Notes |
| --- | --- | --- |
| Gouraud shading | **Done** | `RAST_MODE` bit 2 |
| Flat shading, one colour for many triangles | **Done** | `RAST_COLOR` |
| Flat shading, a colour for each triangle of a mesh | **Missing** | Needs a state write per triangle today (7 bytes), or shading on with three equal colours. A "colour of the first vertex" bit would do it |
| A vertex format that is stated, not implied | **Missing** | Nothing checks that the mode at loading and the mode at drawing agree (`command-stream.md`, rough edge 1) |

## 7. Texturing

| Item | Status | Notes |
| --- | --- | --- |
| One texture unit | **Done** | |
| Two or more texture units | **No?** | Light maps would be a second pass with a multiplying blend (section 9) |
| Sizes 1 to 256 a side, powers of two, not only square | **Done** | `RAST_TEX_SIZE` |
| Sizes above 256 | **No?** | The per-pixel division gives 8 bits of texel |
| Sizes that are not powers of two | **No?** | |
| Texel format RGB565 | **Done** | |
| Texel format ARGB1555 | **Done** | |
| Texel format ARGB4444 | **Done** | |
| 8-bit formats: palette, intensity, alpha with intensity | **No?** | Would halve texture memory and traffic; a second texel path |
| Compressed formats | **No?** | |
| Addressing: repeat | **Done** | The default |
| Addressing: clamp to edge | **Done** | `RAST_TEX_SIZE` bit 11 for u, bit 12 for v, so a texture can repeat one way and stop the other. Per mip level; with bilinear filtering no texel of the opposite edge is mixed in |
| Addressing: mirror | **No?** | |
| Border colour | **No?** | |
| Nearest filter | **Done** | |
| Bilinear filter | **Done** | `RAST_MODE` bit 5; weights in sixteenths |
| Separate filters for enlarging and for reducing | **Missing** | One bit serves both |
| Mip levels, the level chosen per pixel | **Done** | `RAST_MODE` bit 7, `RAST_TEX_SIZE` bit 8. From 1/w per pixel plus the triangle's LOD base |
| Trilinear filter | **Done** | `RAST_MODE` bit 10; two clocks a pixel |
| LOD bias, a forced level | **Done** | In the library, through the LOD base |
| LOD kept within the levels there are | **Done** | |
| Anisotropic filter | **No?** | |
| Perspective correction per pixel | **Done** | `RAST_MODE` bit 6; one division a pixel, within 1/16 texel |
| Colour combine: texture times colour (modulate) | **Done** | The only one. With a white colour it is "replace" |
| Alpha combine: constant alpha times the texture's | **Done** | |
| Other combines: add, decal by the texture's alpha, texture alpha only | **Missing** | One combine register with a few modes; the Voodoo's has many |
| Colour key on a texture | **No?** | ARGB1555 with the alpha test does it |
| Textures in the SDRAM, in Morton order, mip levels behind | **Done** | |
| Upload | **Done** | Block write to `MEM_DATA`, 150,000 words a second |
| Mip levels made | **Done** | By the library on the PC |
| Texture cache, flushed by command after a change | **Done** | `RAST_CTRL` bit 1 |
| Cube maps, 3D textures, projected textures, bump maps | **No?** | |

## 8. Fog

| Item | Status | Notes |
| --- | --- | --- |
| Fog per pixel from a table of 64 amounts by depth | **Done** | `RAST_MODE` bit 9, `RAST_FOG_TABLE`; between entries the amount goes evenly |
| Fog colour | **Done** | `RAST_FOG_COLOR` |
| Linear, exponential and any other curve | **Done** | The PC fills the table |
| Fog by distance (w), not by depth | **No?** | With z it thins out towards the far plane as z does |
| Fog amount per vertex | **No?** | |

## 9. Tests and blending

What happens to a pixel, in order: inside the target; texture; combine with the colour; fog;
alpha test and depth test; depth write; blend; dither; write.

| Item | Status | Notes |
| --- | --- | --- |
| Alpha test, eight compare functions, 8-bit reference value | **Done** | `RAST_ALPHA_TEST`. A pixel that fails writes neither colour nor depth |
| Depth test | **Done** | section 4 |
| Stencil test | **No?** | section 3 |
| Blending off | **Done** | 1.11 clocks a pixel |
| Alpha blending: the pixel's alpha of it over what is there | **Done** | `RAST_BLEND` bit 8; 2.59 clocks a pixel |
| Additive blending: the pixel's alpha of it added | **Done** | `RAST_BLEND` bit 9; stops at white |
| Alpha from: a constant | **Done** | `RAST_BLEND` bits 7:0 |
| Alpha from: the texture | **Done** | section 7 |
| Alpha from: the vertices | **Planned** | section 6 |
| Multiplying blend (what is there times the pixel) | **Missing** | For light maps and shadows; needs no alpha. Listed in `alpha.md` as not built |
| A free choice of source and destination factors | **Missing** | The three modes above cover most uses; a factor table is the regular form |
| Subtractive blending | **No?** | |
| Blending with destination alpha | **No?** | section 3 |
| Sorting of translucent triangles | **No** | The program's business (`alpha.md`) |
| Ordered dithering, 4x4 | **Done** | `RAST_MODE` bit 3; also on blended pixels |

## 10. 2D unit

| Item | Status | Notes |
| --- | --- | --- |
| Fill a rectangle | **Done** | |
| Outline a rectangle | **Done** | |
| Copy a rectangle between surfaces, with a key colour | **Done** | Clipped to the destination |
| Stretched copies, lines, text, raster operations | **No?** | A textured triangle pair does the first |

## 11. Commands, state and status

| Item | Status | Notes |
| --- | --- | --- |
| State as registers, readable | **Done** | |
| Commands sent back to back without polling | **Done** | A write waits while the unit is busy |
| Busy bit | **Done** | `RAST_CTRL` bit 0 |
| Counters: triangles, pixels, pixels written, texture blocks fetched, busy clocks, cache clocks | **Done** | `RAST_TRIANGLES` and on |
| Capability or version register | **Missing** | There is an ID with a version number that has never changed (`0x56470001`). The library finds out what a bitstream has by writing registers and reading them back |
| Several state items in one command | **Missing** | 7 bytes an item (`command-stream.md`, rough edge 5) |
| Packets, a command FIFO, display lists in the SDRAM | **Missing** | Notes in `command-stream.md`; nothing decided |
| A faster link than 3 Mbaud | **Planned** | `plan.md` phase 7. The link is what limits the triangle rate today: the FPGA is busy 9 % of the time at 17,200 triangles a second |
| Compatibility with Glide's registers | **No** | `plan.md`: a possible later project, not a goal |

## 12. Speed, as measured on the board

| | |
| --- | --- |
| Pixels, opaque | 1.11 clocks a pixel: 75 million a second |
| Pixels, blended | 2.59 clocks a pixel: 32 million a second |
| Pixels, trilinear | 2 clocks a pixel before blending |
| Setup of an indexed triangle, depth only / everything on | about 200 / 310 clocks |
| Triangles a second over the link, indexed strips, depth only | 50,013 (the FPGA busy 18 % of the time) |
| The same with shading, texture, perspective, mip levels | 17,202 (busy 9 %) |
| Demo, 96 triangles and 85,600 pixels a frame | 2.80 ms busy a frame at 60 frames a second |

| Item | Status | Notes |
| --- | --- | --- |
| 10,000 triangles a frame | **Planned** | Proposal `goal-10k-tris.md`; open there: 60 or 30 frames a second |
| Setup that overlaps drawing | **Planned** | Part of the same proposal |
| More than one pixel a clock | **Planned** | `plan.md` phase 7 |
| A culled triangle dropped as soon as its winding is known | **Done** | Ten clocks into edge setup: 39 clocks a culled triangle with depth only, measured on the board (about 180 before) |
| A culled triangle found before primitive assembly's perspective work | **Planned** | Part of the same proposal. A culled triangle in perspective still pays primitive assembly's products: 98 clocks with everything on |

## 13. The checklist in short

**Done:** RGB565 targets up to 1024x1024, page flip, render to texture; 16-bit depth with
eight functions, write switch, clear value, depth only; indexed lists, strips and fans with
restart, culling in every submission format, three formats of single triangles, setup in the FPGA, sub-pixel
positions, guard band; Gouraud and constant colour; one texture of up to 256x256 in three
formats, repeat, nearest, bilinear, mip levels, trilinear, perspective correction; table fog;
alpha test; alpha and additive blending; dithering; 2D fill, box and copy; counters; a
scissor rectangle; clamp addressing for each of u and v.

**Planned:** vertex alpha and, with it, perspective-correct colour; 640x480 with its depth buffer; a faster link; 10,000 triangles a
frame with overlapping setup; more pixels a clock.

**Missing**, in the order proposed for the plan:

1. A multiplying blend, and with it a table of blend factors.
2. A colour combine register (add, decal, texture alpha only).
3. The LOD base worked out in the FPGA: it makes the index stream regular.
4. A capability and version register.
5. Depth bias.
6. Separate filters for enlarging and reducing.
7. Flat shading from the first vertex; a stated vertex format; `draw(first, count)`.
8. Drawing into a texture with alpha; the stipple pattern.
9. More than 256 vertices; packets and a command FIFO. These depend on the link and on
    `goal-10k-tris.md`.

**No, decided:** transform and lighting, viewport transform, clipping to the view volume,
sorting of translucent triangles, Glide register compatibility, culling in the FPGA for
triangles sent one by one (the library does it).

**No?, proposed here and for you to confirm or move:** stencil; destination alpha; 24- or
32-bit colour and depth; a W buffer; a depth buffer for each target; colour write masks; logic
operations; anti-aliasing; points and lines; specular colour;
per-vertex fog and fog by distance; a second texture unit; textures above 256 or not powers of
two; 8-bit and compressed texel formats; mirror addressing and border colour; texture colour
key; anisotropic filtering; cube, 3D, projected and bump maps; subtractive blending; stretched
copies, lines, text and raster operations in the 2D unit.
