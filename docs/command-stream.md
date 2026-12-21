# Command stream

How the PC tells the FPGA what to draw, as built on 2026-12-20, in one place. The details are in
the headers of `rtl/host/host_bridge.sv` (wire format) and `rtl/rast/rast_regs.sv` (the
rasteriser's registers and word layouts); `docs/glossary.md` has the terms.

## Summary

There is no command stream of the graphics unit's own. The PC reads and writes **registers** over
a serial line, and the registers' addresses do the work of opcodes. Drawing a triangle is a block
of 16-bit words written to one register; render state is one register write per item. It is the
3dfx Voodoo's model (memory-mapped registers, a write to the last one starts the triangle), not
the PlayStation's or the N64's (a stream of self-describing command packets).

## Transport

| | |
| --- | --- |
| Line | USB serial, 3 Mbaud: 300,000 bytes a second |
| `W` addr16 data32 | write a register: 7 bytes, no reply |
| `R` addr16 | read a register: 3 bytes, reply 4 bytes |
| `w` addr16 n16 data16 x (n+1) | block write, every word to the same register: 5 bytes + 2 a word |
| `r` addr16 n16 | block read from one register: reply 2 bytes a word |
| Flow control | none on the line. The FPGA has a FIFO of 4,096 bytes; the PC never has more than 4,000 bytes out without a reply to a read, and asks for one when it would |
| Synchronisation | a write to a drawing unit stalls the register bus until the unit has finished what it was doing, so commands are sent back to back without polling |

## Address map

| Address | Unit |
| --- | --- |
| 0x0000 | system: ID, LEDs, buttons, frame counter |
| 0x0100 | SDRAM access: `MEM_ADDR`, and `MEM_DATA` which steps the address on every access. Textures and pictures are uploaded with a block write to it |
| 0x0200 | memory self-test |
| 0x0300 | display: which surface is shown (`FB_BASE`), page flip at vertical blank |
| 0x0400 | 2D blitter: FILL, BOX, COPY on rectangles |
| 0x0500 | rasteriser |

## Rasteriser commands

| To do | What is sent | Bytes |
| --- | --- | --- |
| Set render state | `W` to `RAST_MODE` (depth test and write, shading, dithering, texture, filtering, perspective, mip, Morton, fog, trilinear, setup stages), `RAST_COLOR`, `RAST_DST_BASE`, `RAST_DST_SIZE`, `RAST_TEX_BASE`, `RAST_TEX_SIZE`, `RAST_FOG_COLOR`, `RAST_FOG_TABLE` | 7 each |
| Clear depth, flush the texture cache, zero the counters | `W` to `RAST_CTRL` | 7 |
| Draw one triangle, not indexed | `w` to `RAST_PARAM`: the triangle's parameter words, in one of three formats chosen by `RAST_MODE` bits 11 and 12. The last word starts the drawing | see below |
| Load vertices | `W` to `RAST_VTX_ADDR` (first index; not needed when continuing), then `w` to `RAST_VTX_DATA`: 3 to 11 words a vertex | 5 + 6..22 a vertex |
| Draw indexed triangles | `W` to `RAST_PRIM` when topology or culling changes, then `w` to `RAST_INDEX`: one word an index. The index that completes a triangle draws it | 5 + 2 an index |
| Read statistics | `R` of the counters at +0x24..+0x38 | 3 each |

**Triangle formats on `RAST_PARAM`** (words that the mode does not use are not sent):

| Format | Mode bits 12, 11 | Words | Bytes a triangle |
| --- | --- | --- | --- |
| `gradients` | 0, 0 | 25 to 62: edge parameters, then start value and two gradients of each attribute | 55 to 129 |
| `positions` | 0, 1 | 12 to 49: three vertex positions, then the same attribute words | 29 to 103 |
| `vertices` | 1, 1 | 9 to 34: three vertices, attribute by attribute | 23 to 73 |

**A vertex in the vertex buffer** (256 vertices, 8-bit indices), 16 words of which the mode's are
written: x, y (12.4, signed); z; with shading R/G and B; with texture u and v (32 bits each); with
perspective 1/w (32 bits).

**An index word:** bits 7:0 the index, bit 15 primitive restart. `RAST_PRIM`: bits 1:0 topology
(list, strip, fan), bit 2 back-face culling on, bit 3 which winding is culled.

Measured on the board, a 15 x 15 grid of quads, triangles a second (bytes a triangle):

| | `vertices` | `indexed`, list | `indexed`, strips |
| --- | --- | --- | --- |
| depth only | 12,361 (23.0) | 28,128 (9.5) | 49,555 (5.8) |
| shading, texture, perspective, mip | 3,858 (73.1) | 13,208 (20.6) | 14,481 (16.9) |

## What the pipeline looks like behind it

    RAST_INDEX -> primitive assembly -> edge setup -> culling -> attribute setup -> rasteriser
                  (vertex buffer)          ^                          ^
    RAST_PARAM ---- vertices format -------+                          |
               ---- positions format ------+ (attribute words pass) --+
               ---- gradients format ----------------------------------> rasteriser

Vertices are in screen space: the PC transforms, lights and projects them, and keeps them beyond
the near plane.
The FPGA has no viewport transform and no clipping; positions may be up to 2,047 pixels outside
the surface (a guard band), and pixels outside are not drawn.

## How it compares

| System | Command model | Vertices |
| --- | --- | --- |
| This design | Register writes; a block of words to one register | 256-entry post-transform vertex buffer, 8-bit indices, list/strip/fan |
| 3dfx Voodoo 1 | Registers: start values and gradients, `triangleCMD` draws. PC does setup | none (our `gradients` format) |
| 3dfx Voodoo 2, Banshee | The same registers plus a setup engine (`sVx`, `sARGB`, ..., `sDrawTriCMD`) and a command FIFO of packets: a header with a register mask or vertex layout, then the data | per-packet vertex stream with strips and fans; no indices |
| N64 | Display lists of 64-bit commands. The RSP microcode's `G_VTX` loads vertices into a buffer of 16 or 32 (more in some microcodes), `G_TRI1` draws by index; the RDP's triangle commands carry edge and gradient coefficients | closest to ours: small indexed vertex buffer in front of a `gradients`-format rasteriser |
| PlayStation | `GP0` packets: the opcode byte says primitive type and which attributes follow | in the packet, no sharing |
| Direct3D 7 and later | Draw calls on vertex buffers with a declared vertex format and 16-bit index buffers; state set separately | buffers in memory, any size |

## Where the vertex buffer does not sit well in it

Known rough edges of the design as built. None is a bug; each is a place where a standard design
does something more regular.

1. **Vertex format is implied.** Which words a vertex has is decided by `RAST_MODE` when it is
   written, and again by `RAST_MODE` when it is drawn. Nothing in the FPGA checks that the two
   agree; the library does. A vertex format register of the buffer's own (Direct3D's FVF, the
   Voodoo 2 packet's layout mask) would say it once.
2. **The index stream is not only indices.** With texture and mip on, the word after each index
   that completes a triangle is that triangle's LOD base, which the PC still works out. The
   stream's layout so depends on the mode. It goes away when attribute setup computes the LOD
   base from the texture-coordinate gradients.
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
6. **Flow control is by replies.** Every 4,000 bytes the PC waits for a read to come back. For
   strips with attributes this is most likely what limits the rate (not measured by itself).

Possible directions, none decided: (a) keep the register model and regularise it: a vertex format
register, LOD in the FPGA, a draw-range register; (b) put a packet layer on the byte stream (a
header with an opcode and a count; state, vertex and index packets), decoded once in front of the
units, as the Voodoo 2's command FIFO does; (c) display lists in the SDRAM that the FPGA runs by
itself, which takes the serial line out of the frame loop for anything that does not change.
