# Command stream

How the PC tells the FPGA what to draw, in one place. The details are in the headers of `rtl/host/host_bridge.sv` (wire format) and `rtl/rast/rast_regs.sv` (the
rasteriser's registers and word layouts); [glossary.md](glossary.md) has the terms.

## Summary

There is no command stream of the graphics unit's own. The PC reads and writes **registers** over
a serial line or the FT232H link, and the registers' addresses do the work of opcodes. Vertices are a block
of 16-bit words written to one register, and triangles are their indices written to another; render state is one register write per item. It is the
3dfx Voodoo's model (memory-mapped registers, a write to the last one starts the triangle), not
the PlayStation's or the N64's (a stream of self-describing command packets).

## Transport

| | |
| --- | --- |
| Line | USB serial, 3 Mbaud: 300,000 bytes a second. Or the FT232H link, 14.8 million, with the same commands ([ft232h-link.md](ft232h-link.md)). Both may be open; one program at a time should draw |
| `W` addr16 data32 | write a register: 7 bytes, no reply |
| `R` addr16 | read a register: 3 bytes, reply 4 bytes |
| `w` addr16 n16 data16 x (n+1) | block write, every word to the same register: 5 bytes + 2 a word |
| `r` addr16 n16 | block read from one register: reply 2 bytes a word |
| Flow control | the FT232H link: a full FIFO makes the PC's write wait. The serial line: none. The FPGA has a FIFO of 4,096 bytes; the PC never has more than 4,000 bytes out without a reply to a read, and asks for one when it would |
| Synchronisation | a write waits on the register bus until what it depends on is ready ("What waits for what", below), so commands are sent back to back without polling |

## Address map

| Address | Unit |
| --- | --- |
| 0x0000 | system: ID, LEDs, buttons, frame counter |
| 0x0100 | SDRAM access: `MEM_ADDR`, and `MEM_DATA` which steps the address on every access. Textures and pictures are uploaded with a block write to it |
| 0x0200 | memory self-test |
| 0x0300 | display: which surface is shown (`FB_BASE`), page flip at vertical blank. After a reset the start screen, at address 0 |
| 0x0400 | 2D blitter: FILL, BOX, COPY on rectangles |
| 0x0500 | rasteriser |

## Rasteriser commands

| To do | What is sent | Bytes |
| --- | --- | --- |
| Set render state | `W` to `RAST_MODE` (depth test and write, shading, dithering, texture, filtering, perspective, mip, Morton, fog, trilinear, vertex alpha, two textures, colour in perspective), `RAST_DEPTH` (depth compare function, depth clear value, depth only), `RAST_BLEND` (alpha blending on, the blend mode, the constant alpha), `RAST_ALPHA_TEST`, `RAST_COMBINE`, `RAST_COLOR`, `RAST_DST_BASE`, `RAST_DST_SIZE`, `RAST_TEX_BASE`, `RAST_TEX_SIZE` (size, mip levels, texel format, clamping), `RAST_TEX2_BASE`, `RAST_TEX2_SIZE` (the second texture: the same, its filtering, the combine mode), `RAST_TEX_LOD`, `RAST_SCISSOR_MIN`, `RAST_SCISSOR_MAX`, `RAST_FOG_COLOR`, `RAST_FOG_TABLE` | 7 each |
| Clear depth, flush the texture cache, zero the counters | `W` to `RAST_CTRL` | 7 |
| Load vertices | `W` to `RAST_VTX_ADDR` (first index; not needed when continuing), then `w` to `RAST_VTX_DATA`: 3 to 15 words a vertex | 5 + 6..30 a vertex |
| Draw triangles | `W` to `RAST_PRIM` when topology or culling changes, then `w` to `RAST_INDEX`: one word an index. The index that completes a triangle draws it | 5 + 2 an index |
| Read statistics | `R` of the counters at +0x24..+0x38 | 3 each |

**There is one way to send a triangle:** three indices of vertices in the vertex buffer. The library drives version 3 of the registers
only and refuses a design of another version. (`RAST_MODE` bit 11 and the address +0x10 are free and read 0.)

**A vertex in the vertex buffer** (256 vertices, 8-bit indices), 16 words of which the mode's are
written: x, y (12.4, signed); z; with shading R/G and A/B (alpha is looked at with mode bit 12 only); with texture u and v (32 bits each); with
perspective 1/w (a 32-bit floating point number); with two textures u2 and v2 (32 bits each).

**1/w** may be in any unit, since only how the three of a triangle compare counts. The sign is not looked at, and a number with
exponent 0 is 0. Primitive assembly gives the largest of the three its first 1 at bit 30 of Q, and moves the others right by the difference of the exponents; what falls out at the end is dropped.

**An index word:** bits 7:0 the index, bit 15 primitive restart. `RAST_PRIM`: bits 1:0 topology
(list, strip, fan), bit 2 back-face culling on, bit 3 which winding is culled.

**Depth state:** `RAST_MODE` bit 0 depth test on, bit 1 depth write on. `RAST_DEPTH` (+0x54): bits
15:0 the depth clear value, bits 18:16 the depth compare function (a bit each for less, equal,
greater: 1 is less, 3 less or equal, 7 always), bit 19 depth only (no colour write).

**Blend state:** `RAST_BLEND` (+0x58): bits 7:0 the constant alpha; bit 8 alpha blending on (alpha
of the pixel over what is in the framebuffer); bits 10:9 the blend mode: 0 that, 1 additive
(alpha of the pixel added to it), 2 multiplying (what is there times the pixel), 3 premultiplied
alpha (the pixel, plus the rest of its alpha of what is there; such a pixel is not put in fog). A
pixel's alpha is the constant alpha times the vertices', with vertex alpha, times its texture's, if the
texture has one.

**Colour combine mode:** `RAST_COMBINE` (+0x84): bits 2:0 how the texture's colour is combined with the vertex
colour (0 modulate, 1 modulate 2x, 2 add, 3 add signed, 4 to 7 decal by the texture's alpha); bit 4 leaves the
texture's alpha out of the pixel's alpha, bit 5 the vertices' ([colour-and-alpha.md](colour-and-alpha.md)).

**Alpha test:** `RAST_ALPHA_TEST` (+0x5C): bits 7:0 the alpha reference value, bits 10:8 the alpha
compare function (a bit each for less, equal, greater, as for the depth; 7, always, after reset). A
pixel whose alpha fails writes nothing, no depth either.

**Texel format:** `RAST_TEX_SIZE` bits 10:9: 0 RGB565, 1 ARGB1555, 2 ARGB4444. It is part of
binding a texture, like its size. ([texturing.md](texturing.md).)

**Colour in perspective (ATT-07):** `RAST_MODE` bit 14, with bits 2 (shading) and 6 (perspective): the vertices' colour and
alpha are divided per pixel as the texture coordinates are. Without texture a vertex then has 1/w after its colour. ([colour-and-alpha.md](colour-and-alpha.md).)

**Texture addressing:** `RAST_TEX_SIZE` bit 11: u is clamped at the texture's edges; bit 12: v
is. Without, the coordinate wraps around and the texture repeats. Also part of binding a
texture.

**Second texture:** `RAST_MODE` bit 13, with bit 4 (texture). `RAST_TEX2_BASE` (+0x78) is its address,
`RAST_TEX2_SIZE` (+0x7C) its size, texel format and clamping in the same bits as `RAST_TEX_SIZE`; bit
13 bilinear filtering of this one; bits 16:14 the combine mode: 0 modulate, 1 modulate 2x, 2 add, 3 add
signed, 4 mixed by the vertices' alpha, 5 by this one's. Bit 8: its mip levels follow it; bit 17: trilinear filtering of this one. Its alpha is used by mode 5 alone.
([texturing.md](texturing.md).)

**Mip level selection (GEO-18):** `RAST_TEX_LOD` (+0x80). Triangle setup works out each triangle's LOD, and the FPGA adjusts it for each
pixel's distance. Bits 11:0 are the LOD bias, signed, in sixteenths of a level. With bit 12 they are a fixed level instead: the LOD
of every pixel. Bits 27:16 and bit 28 are the same two for the second texture. ([triangle-setup.md](triangle-setup.md).)

**What the design has (CMD-05):** three read-only registers, so that a program reads what a
bitstream is and need not try. The library refuses a design of another version, or without one of the fifteen capabilities; it has no way round for one that is missing. `RAST_CAPS` (+0x68): bits 31:24 the version of what the
registers and commands mean (3 now, since 1/w is a floating point number and triangles come from the
vertex buffer only; it goes up when one of them changes its meaning, not when a capability is
added), bits 23:0 a bit for each capability. Every design of version 3 has all of today's: 0 edge setup and 1 attribute setup (together triangle setup), 2 the vertex buffer with
culling, 3 `RAST_DEPTH`, 4 `RAST_BLEND`, 5 `RAST_ALPHA_TEST` and texel formats with alpha, 6
the scissor rectangle, 7 clamped texture coordinates, 8 the multiplying and premultiplied
blend modes, 9 a second texture, 10 mip levels and trilinear filtering for that one, 11 vertex alpha, 12 `RAST_COMBINE`, 13 two textures mixed by an alpha, 14 colour and
alpha in perspective. `RAST_LIMITS` (+0x6C): sizes as powers
of two: bits 3:0 the largest texture's side, 7:4 the texture cache's blocks, 11:8 the vertex
buffer's vertices, 15:12 the multiple a texture's address is. `RAST_DEPTH_WORDS` (+0x70): the
words of the depth buffer. A design from before them reads 0 in all three.

**Scissor rectangle:** `RAST_SCISSOR_MIN` (+0x60): bits 10:0 its left column, bits 26:16 its top
row. `RAST_SCISSOR_MAX` (+0x64): the first column right of it and the first row below it, in the
same bits. Triangles draw only inside it, and inside the target. After reset 0, 0 and 1024,
1024, which is everything; there is no enable bit. Two writes, 14 bytes, to change it.

The library sends all meshes as batches of up to 256 vertices, each once, and then indices ([graphics-api.md](graphics-api.md)). With shading, texture, perspective and mip levels, on a grid
of small quads, that is 18.6 bytes a triangle as a list and 14.7 as strips; with shading alone 11.7 and 7.9 ([performance.md](performance.md) has the rates).

## What waits for what

    RAST_INDEX -> primitive assembly -> edge setup (culling) -> attribute setup -> drawing
                  (vertex buffer)

Up to three triangles are on their way: one is drawn, the next is in edge and attribute setup or waits behind it, and the vertices of the one after that are assembled. A write waits by its kind
(`rtl/rast/rast_write_kind.sv`):

| A write to | waits until |
| --- | --- |
| `RAST_PRIM`, `RAST_INDEX` | primitive assembly is free |
| `RAST_VTX_ADDR`, `RAST_VTX_DATA` | primitive assembly has read the vertices of the triangle before it |
| every other register: state, `RAST_CTRL` | everything before it has finished |

So the state never changes under a triangle, and a write of 0 to `RAST_CTRL` waits for all drawing. Reads of the rasteriser's registers never wait, but they stand behind the writes before them in the
link's FIFO. The PC's access to the memory waits while a unit draws: a pixel read back is the finished one, and a texture is not written under a triangle. The two links' bridges take turns on the
register bus (`rtl/host/host_arbiter.sv`).

Vertices are in screen space: the PC transforms, lights and projects them, and keeps them beyond
the near plane.
The FPGA has no viewport transform and no clipping; positions may be up to 2,047 pixels outside
the surface (a guard band), and pixels outside are not drawn.

## How it compares

| System | Command model | Vertices |
| --- | --- | --- |
| This design | Register writes; a block of words to one register | 256-entry post-transform vertex buffer, 8-bit indices, list/strip/fan |
| 3dfx Voodoo 1 | Registers: start values and gradients, `triangleCMD` draws. PC does setup | none |
| 3dfx Voodoo 2, Banshee | The same registers plus a setup engine (`sVx`, `sARGB`, ..., `sDrawTriCMD`) and a command FIFO of packets: a header with a register mask or vertex layout, then the data | per-packet vertex stream with strips and fans; no indices |
| N64 | Display lists of 64-bit commands. The RSP microcode's `G_VTX` loads vertices into a buffer of 16 or 32 (more in some microcodes), `G_TRI1` draws by index; the RDP's triangle commands carry edge and gradient coefficients | closest to ours: small indexed vertex buffer, setup before the rasteriser |
| PlayStation | `GP0` packets: the opcode byte says primitive type and which attributes follow | in the packet, no sharing |
| Direct3D 7 and later | Draw calls on vertex buffers with a declared vertex format and 16-bit index buffers; state set separately | buffers in memory, any size |

## Where the vertex buffer does not sit well in it

Known rough edges of the design as built. None is a bug; each is a place where a standard design
does something more regular.

1. **Vertex format is implied.** Which words a vertex has is decided by `RAST_MODE` when it is
   written, and again by `RAST_MODE` when it is drawn. Nothing in the FPGA checks that the two
   agree; the library does. A vertex format register of the buffer's own (Direct3D's FVF, the
   Voodoo 2 packet's layout mask) would say it once.
2. **Half of each index is padding:** 8 bits and the restart flag in a word of 16. Texture coordinates take 32 bits each where 16 would do for most
   textures. Packed tightly, a vertex with colour, one texture and 1/w would be about 16 bytes and not 22 (an estimate).
3. **Drawing is a side effect.** There is no draw command with a count: the index that completes
   a triangle draws it. A run of consecutive vertices cannot be drawn without sending an index
   for each (no `draw(first, count)`).
4. **256 vertices is a batch size, not a mesh size.** A mesh with more vertices is cut up by the
   PC. Since the vertices are post-transform they are sent again every frame anyway, so the
   buffer works as the N64's does: load a batch, draw from it, load the next. A buffer that
   holds a mesh across frames only makes sense once transform moves into the FPGA; then it
   would live in the SDRAM with 16-bit indices, and this memory would be the cache behind it.
5. **State costs 7 bytes an item**, with no way to send several items in one command, and the
   block write addresses one register only.
6. **Flow control is by replies** on the serial line: every 4,000 bytes the PC waits for a read to come back. The FT232H link does not need it.

Possible directions, none decided: (a) keep the register model and regularise it: a vertex format
register, a draw-range register; (b) put a packet layer on the byte stream (a
header with an opcode and a count; state, vertex and index packets), decoded once in front of the
units, as the Voodoo 2's command FIFO does; (c) display lists in the SDRAM that the FPGA runs by
itself, which takes the link out of the frame loop for anything that does not change. What each would take is thought through in
[archive/register-bus-notes.md](archive/register-bus-notes.md).
