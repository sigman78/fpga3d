# Command stream

How the PC tells the FPGA what to draw, as built on 2026-12-20 (a second line since 2026-12-28), in one place. The details are in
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
| Line | USB serial, 3 Mbaud: 300,000 bytes a second. Or the FT232H link, 14.8 million, with the same commands (`ft232h-link.md`). Both may be open; one program at a time should draw |
| `W` addr16 data32 | write a register: 7 bytes, no reply |
| `R` addr16 | read a register: 3 bytes, reply 4 bytes |
| `w` addr16 n16 data16 x (n+1) | block write, every word to the same register: 5 bytes + 2 a word |
| `r` addr16 n16 | block read from one register: reply 2 bytes a word |
| Flow control | the FT232H link: a full FIFO makes the PC's write wait. The serial line: none. The FPGA has a FIFO of 4,096 bytes; the PC never has more than 4,000 bytes out without a reply to a read, and asks for one when it would |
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
| Set render state | `W` to `RAST_MODE` (depth test and write, shading, dithering, texture, filtering, perspective, mip, Morton, fog, trilinear, triangle setup, vertex alpha, two textures), `RAST_DEPTH` (depth compare function, depth clear value, depth only), `RAST_BLEND` (alpha blending on, additive, alpha), `RAST_COLOR`, `RAST_DST_BASE`, `RAST_DST_SIZE`, `RAST_TEX_BASE`, `RAST_TEX_SIZE` (size, mip levels, texel format, clamping), `RAST_TEX2_BASE`, `RAST_TEX2_SIZE` (the second texture: the same, its filtering, the combine mode), `RAST_SCISSOR_MIN`, `RAST_SCISSOR_MAX`, `RAST_FOG_COLOR`, `RAST_FOG_TABLE` | 7 each |
| Clear depth, flush the texture cache, zero the counters | `W` to `RAST_CTRL` | 7 |
| Draw one triangle, not indexed | `w` to `RAST_PARAM`: the triangle's parameter words, in one of two formats chosen by `RAST_MODE` bit 11. The last word starts the drawing | see below |
| Load vertices | `W` to `RAST_VTX_ADDR` (first index; not needed when continuing), then `w` to `RAST_VTX_DATA`: 3 to 15 words a vertex | 5 + 6..30 a vertex |
| Draw indexed triangles | `W` to `RAST_PRIM` when topology or culling changes, then `w` to `RAST_INDEX`: one word an index. The index that completes a triangle draws it | 5 + 2 an index |
| Read statistics | `R` of the counters at +0x24..+0x38 | 3 each |

**Triangle formats on `RAST_PARAM`** (words that the mode does not use are not sent):

| Format | Mode bit 11 | Words | Bytes a triangle |
| --- | --- | --- | --- |
| `unindexed` | 1 | 9 to 45: three vertices, attribute by attribute. The FPGA does the triangle setup | 23 to 95 |
| `pc_setup` (**obsolete**) | 0 | 25 to 74: edge parameters, then start value and two gradients of each attribute. The PC does the triangle setup | 55 to 153 |

`pc_setup` is kept, and tested, for comparing with: it is the check on the FPGA's own setup. New programs should
not use it. Mode bit 12, with shading: the vertices' colours have an alpha (`vertex-alpha.md`), which `pc_setup`
cannot have. In version 1 of the registers bit 11 was edge setup
alone and bit 12 attribute setup. The library drives version 2 only and refuses a design of another version.

**A vertex in the vertex buffer** (256 vertices, 8-bit indices), 16 words of which the mode's are
written: x, y (12.4, signed); z; with shading R/G and A/B (alpha is looked at with mode bit 12 only); with texture u and v (32 bits each); with
perspective 1/w (32 bits); with two textures u2 and v2 (32 bits each).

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
texture's alpha out of the pixel's alpha, bit 5 the vertices' (`vertex-alpha.md`).

**Alpha test:** `RAST_ALPHA_TEST` (+0x5C): bits 7:0 the alpha reference value, bits 10:8 the alpha
compare function (a bit each for less, equal, greater, as for the depth; 7, always, after reset). A
pixel whose alpha fails writes nothing, no depth either.

**Texel format:** `RAST_TEX_SIZE` bits 10:9: 0 RGB565, 1 ARGB1555, 2 ARGB4444. It is part of
binding a texture, like its size. (`alpha.md` has all three in full.)

**Colour in perspective (ATT-07):** `RAST_MODE` bit 14, with bits 2 (shading) and 6 (perspective), for indexed triangles: the vertices' colour and
alpha are divided per pixel as the texture coordinates are. Without texture a vertex then has 1/w after its colour. To a triangle sent on `RAST_PARAM`
the bit does nothing. (`perspective-colour.md`.)

**Texture addressing:** `RAST_TEX_SIZE` bit 11: u is clamped at the texture's edges; bit 12: v
is. Without, the coordinate wraps around and the texture repeats. Also part of binding a
texture.

**Second texture:** `RAST_MODE` bit 13, with bit 4 (texture). `RAST_TEX2_BASE` (+0x78) is its address,
`RAST_TEX2_SIZE` (+0x7C) its size, texel format and clamping in the same bits as `RAST_TEX_SIZE`; bit
13 bilinear filtering of this one; bits 16:14 the combine mode: 0 modulate, 1 modulate 2x, 2 add, 3 add
signed, 4 mixed by the vertices' alpha, 5 by this one's (`vertex-alpha.md`). Bit 8: its mip levels follow it; bit 17: trilinear filtering of this one. Its alpha is used by mode 5 alone.
(`two-textures.md`, `second-texture-mip-levels.md`.)

**Mip level selection (GEO-18):** `RAST_TEX_LOD` (+0x80). Triangle setup works out each triangle's LOD, and the FPGA adjusts it for each
pixel's distance. Bits 11:0 are the LOD bias, signed, in sixteenths of a level. With bit 12 they are a fixed level instead: the LOD
of every pixel. Bits 27:16 and bit 28 are the same two for the second texture. (`triangle-lod.md`.)

**What the design has (CMD-05):** three read-only registers, so that a program reads what a
bitstream can do and need not try. `RAST_CAPS` (+0x68): bits 31:24 the version of what the
registers, parameter words and commands mean (2 now, since `RAST_MODE` bit 11 alone turns
triangle setup on; it goes up when one of them changes its meaning, not when a capability is
added), bits 23:0 a bit for each capability that a design
might lack: 0 edge setup and 1 attribute setup (together triangle setup), 2 the vertex buffer with indexed triangles and
culling, 3 `RAST_DEPTH`, 4 `RAST_BLEND`, 5 `RAST_ALPHA_TEST` and texel formats with alpha, 6
the scissor rectangle, 7 clamped texture coordinates, 8 the multiplying and premultiplied
blend modes, 9 a second texture, 10 mip levels and trilinear filtering for that one, 11 vertex alpha, 12 `RAST_COMBINE`, 13 two textures mixed by an alpha. `RAST_LIMITS` (+0x6C): sizes as powers
of two: bits 3:0 the largest texture's side, 7:4 the texture cache's blocks, 11:8 the vertex
buffer's vertices, 15:12 the multiple a texture's address is. `RAST_DEPTH_WORDS` (+0x70): the
words of the depth buffer. A design from before them reads 0 in all three.

**Scissor rectangle:** `RAST_SCISSOR_MIN` (+0x60): bits 10:0 its left column, bits 26:16 its top
row. `RAST_SCISSOR_MAX` (+0x64): the first column right of it and the first row below it, in the
same bits. Triangles draw only inside it, and inside the target. After reset 0, 0 and 1024,
1024, which is everything; there is no enable bit. Two writes, 14 bytes, to change it.

Measured on the board, a 15 x 15 grid of quads, triangles a second (bytes a triangle). Over the serial line, and with the
PC still sending a triangle LOD with each triangle:

| | `unindexed` | `indexed`, list | `indexed`, strips |
| --- | --- | --- | --- |
| depth only | 12,361 (23.0) | 28,128 (9.5) | 49,555 (5.8) |
| shading, texture, perspective, mip | 3,858 (73.1) | 13,208 (20.6) | 14,481 (16.9) |

The same over the FT232H link on 2026-12-30, each grid one batch (`Raster.draw_batch`). With indices the FPGA is busy 84 to 92% of the time:

| | `unindexed` | `indexed`, list | `indexed`, strips |
| --- | --- | --- | --- |
| shading | 96,398 (35.0) | 317,596 (11.7) | 337,303 (7.9) |
| shading, texture, perspective, mip | 55,082 (71.0) | 234,803 (18.6) | 245,426 (14.7) |

The library sends all meshes this way, as batches of up to 256 vertices, each once, and then indices (`draw-calls.md`). `RAST_PARAM` is used by tests only.

## What the pipeline looks like behind it

    RAST_INDEX -> primitive assembly -> edge setup (culling) -> attribute setup -> rasteriser
                  (vertex buffer)          ^
    RAST_PARAM ---- unindexed format ------+
               ---- pc_setup format (obsolete) ----------------------------------> rasteriser

Vertices are in screen space: the PC transforms, lights and projects them, and keeps them beyond
the near plane.
The FPGA has no viewport transform and no clipping; positions may be up to 2,047 pixels outside
the surface (a guard band), and pixels outside are not drawn.

## How it compares

| System | Command model | Vertices |
| --- | --- | --- |
| This design | Register writes; a block of words to one register | 256-entry post-transform vertex buffer, 8-bit indices, list/strip/fan |
| 3dfx Voodoo 1 | Registers: start values and gradients, `triangleCMD` draws. PC does setup | none (our `pc_setup` format) |
| 3dfx Voodoo 2, Banshee | The same registers plus a setup engine (`sVx`, `sARGB`, ..., `sDrawTriCMD`) and a command FIFO of packets: a header with a register mask or vertex layout, then the data | per-packet vertex stream with strips and fans; no indices |
| N64 | Display lists of 64-bit commands. The RSP microcode's `G_VTX` loads vertices into a buffer of 16 or 32 (more in some microcodes), `G_TRI1` draws by index; the RDP's triangle commands carry edge and gradient coefficients | closest to ours: small indexed vertex buffer in front of a rasteriser that takes what our `pc_setup` format has |
| PlayStation | `GP0` packets: the opcode byte says primitive type and which attributes follow | in the packet, no sharing |
| Direct3D 7 and later | Draw calls on vertex buffers with a declared vertex format and 16-bit index buffers; state set separately | buffers in memory, any size |

## Where the vertex buffer does not sit well in it

Known rough edges of the design as built. None is a bug; each is a place where a standard design
does something more regular.

1. **Vertex format is implied.** Which words a vertex has is decided by `RAST_MODE` when it is
   written, and again by `RAST_MODE` when it is drawn. Nothing in the FPGA checks that the two
   agree; the library does. A vertex format register of the buffer's own (Direct3D's FVF, the
   Voodoo 2 packet's layout mask) would say it once.
2. **The index stream was not only indices.** Until 2026-12-22, with texture and mip on, the PC's triangle LOD followed each index
   that completed a triangle. Triangle setup makes that number now, and the stream is indices in every mode.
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
6. **Flow control is by replies** on the serial line. Every 4,000 bytes the PC waits for a read to come back. For
   strips with attributes this is most likely what limits the rate there (not measured by itself). The FT232H link does not need it.

Possible directions, none decided: (a) keep the register model and regularise it: a vertex format
register, a draw-range register; (b) put a packet layer on the byte stream (a
header with an opcode and a count; state, vertex and index packets), decoded once in front of the
units, as the Voodoo 2's command FIFO does; (c) display lists in the SDRAM that the FPGA runs by
itself, which takes the serial line out of the frame loop for anything that does not change.

## Notes: from a register bus to a data plane

Ideas written down on 2026-12-20, after the question whether register writes are still the right
border between the PC and the FPGA. Nothing here is decided or built. Where a statement rests on
a measurement it says so; the rest is reasoning from the code.

### Where things stand

(Written when the serial line was the only one. Over the FT232H link the FPGA is busy 62 to 81 % of the time in the same bench.)

The register interface is not what limits the rate today: the wire is. In the board's bench the
line carries 267,000 to 287,000 of its 300,000 bytes a second in every case but one, and the
framing of register commands is about 3 % of those bytes for bulk data (one 5-byte block header a
strip and a vertex load; worked out from the bench's structure, not measured). The exception is
strips with colours or a texture: 217,000 to 245,000 bytes a second with the FPGA busy 37 to 45 %
of the time, so there neither end is full.

What the register interface does is tie three things together that a graphics interface usually
keeps apart. Each has a section below: when a command is sent and when it runs, how the sender
learns that there is room, and what the data looks like on the wire.

### 1. Submission and execution are coupled

How it is: there is one register bus and one master on it, the host bridge. A write to the
rasteriser is not answered until the triangle before it has been drawn, and while the bridge
waits, everything else waits behind it in the 4,096-byte FIFO between the UART and the bridge.

What follows from that:

- **Nothing overlaps.** *(Until 2026-12-29. Since then the next triangle's vertices are taken and it
  is set up while one is drawn: the first two ideas below, `hist/2026-12-29-setup-overlaps-drawing.md`. A change of state
  still waits for everything before it.)* A vertex load for the next batch waits for the current triangle's
  pixels, though it only needs the vertex buffer's write port. Primitive assembly and setup of
  triangle n+1 wait for the pixels of triangle n, though they need neither the SDRAM nor the
  inner loop. Setup is the larger part of a small triangle: about 320 clocks with every
  attribute on (assembly 25 to 120, edge setup about 150, attribute setup 28 and 6 for each
  attribute after the first; about 2,000 before 2026-12-21, when attribute setup divided, 250
  clocks an attribute: `attribute-reciprocal.md`), so setup alone allows about 260,000 such
  triangles a second, and less with their pixels in series.
- **Reads queue behind writes.** A read of a counter or of the busy bit is answered at once by
  the register, but the bridge only gets to it after every write before it. Status read that way
  is the status after the queue has drained, never during.
- **The buffer is counted in the wrong unit.** 4,096 bytes of bridge commands are 56 triangles
  in the `unindexed` format with everything on, or about 240 as strips.
- **What is good about it and must survive:** order. A state change applies to exactly the
  triangles sent after it, a texture upload is finished before the triangle that samples it, a
  read of a pixel sees everything drawn before. No command needs a "wait until done".

Ideas:

- **Cut after primitive assembly.** Assembly copies the three vertices out of the vertex buffer,
  so from there on a triangle does not depend on the buffer. A vertex write then only has to
  wait for the assemblies before it, not for the drawing.
- **Two parameter lists, used in turn.** Setup of the next triangle fills one while the inner
  loop draws from the other. This overlaps setup with drawing without any change at the border.
  The render state has to travel with each list: today the engine reads the mode register while
  it draws, which is safe only because nothing can write it meanwhile.
- **Say which commands are barriers.** Most commands only need to keep their order. A few need
  everything before them finished: changing the surface, writing memory that a queued triangle
  samples (and the texture cache flush that goes with it), reading pixels back, flipping the
  page. Today every command is a barrier; with a queue only these are.
- **A fence command**: "reply with this number when you get here". It is the explicit form of
  what a read does today by accident, and the same command serves flow control and frame pacing.

### 2. Flow control

How it is: the line has none. The PC counts the bytes it has sent since the last reply, and when
the next command would take that above 4,000 it sends a read and **waits for the answer**
(`HostLink._send`). The answer comes when the read reaches the front of the queue, which is when
the FIFO is empty.

So the link is stop-and-wait with a window of one FIFO: fill it, wait until it has drained
completely, wait for the reply to cross the USB, start filling again. While the reply travels
and the first new bytes arrive the FPGA has nothing to do. Where the wire is the slow part this
costs little, because the FIFO is nearly empty anyway and the reply comes at once. Where the
FPGA is the slow part for a while (triangles with many attributes in few bytes: indexed strips)
it would give exactly what the bench shows, neither end full. That is a hypothesis; it has not
been measured.

Ideas, cheapest first:

- **A sliding window, in the library only.** The bridge already answers reads that are sent
  without waiting. Put a read into the stream every 1,000 bytes or so and do not wait for it;
  keep sending as long as the bytes sent since the last reply *received* are below 4,000. The
  FIFO then never runs empty while the PC has more. No change to the FPGA, and it tests the
  hypothesis above: if strips with attributes do not get faster, the cause is elsewhere.
- **Credits.** The FPGA reports how many bytes it has consumed (a counter register, or a byte
  sent back unasked every so many), and the PC sends while sent minus consumed is below the
  FIFO's size. The same idea as above without spending command bytes on it.
- **A deeper FIFO.** A frame of the demo is 1,200 to 7,000 bytes. With 16 KB (8 block RAMs; 154
  of 208 are in use) a whole frame goes out in one burst and flow control is needed once a
  frame. A ring in the SDRAM would hold megabytes, at the price of a place in the SDRAM's queue.
- **Hardware handshake: not on this board.** The FT231X's CTS input goes to the FPGA's JTAG TDO
  pin, which user logic cannot drive. A faster link of the FIFO kind (FT245-style) has
  "full" and "empty" lines of its own, and the question goes away with it.

### 3. The data format is the bus format

How it is: what travels is register accesses, so everything is a 16-bit word (block commands)
or a 32-bit value with a 16-bit address (single writes), and a block goes to one register.

Where that costs bytes:

| Item | Sent as | Needs |
| --- | --- | --- |
| Index | 16 bits | 8, plus the restart flag |
| Colour | two words, 32 bits | 24 |
| u, v | 32 bits each (16.16) | to be decided: 16 bits each cover most textures |
| 1/w | 32 bits | to be decided against the precision rule |
| A state change | 7 bytes | 2 to 5 |
| A block's header | 5 bytes (address and count, 16 bits each) | 2 to 3 |

With depth only, the indices are about 40 % of an indexed strip's bytes and half of each is
padding. A vertex with everything on is 22 bytes and could be about 16. For index-heavy streams
that is 10 to 30 % fewer bytes on the same wire (an estimate), for state-heavy streams (many small
draws, texture changes) more.

Other points:

- **The stream's layout depends on state held elsewhere.** A vertex's words follow from
  `RAST_MODE` at the time. A
  packet that says what it holds (a format mask in its header) can be checked, skipped and
  logged without knowing the registers.
- **Bytes, not words, are the unit to define packets in.** The UART is a byte stream, and so are
  the faster links worth considering. A length in every header also gives back what the bridge
  has today: getting in step again after garbage or after a command cut short.
- **Not everything gains.** A texture upload is 2 bytes a word already.

### 4. A control plane and a data plane

The split that graphics hardware makes, and what would go where:

| | Control plane | Data plane |
| --- | --- | --- |
| What | Registers: read and write, any order | A stream: write only, in order |
| For | Identity, configuration, counters, self-test, display setup, debugging | Vertices, indices, draws, and every state change that must keep its place among them |
| Timing | Answered at once | Queued; runs when the units get to it |
| Replies | Every read | Only to a fence |

Points to settle:

- **Render state belongs to the data plane.** If the mode or the texture could be written
  through the registers while draws are queued, it would overtake them. Either such state is
  only changed by packets in the stream, or a register write to it is a barrier. The Voodoo 2
  does the first: its command FIFO carries register writes as packets, to the same registers.
- **The cheapest form of the split is a second bus master.** The thing that reads the command
  FIFO turns packets into the register writes that exist today, and waits where the bridge
  waits now. The rasteriser's registers do not change. The host bridge stays as the control
  plane's master, with an arbiter between the two; its reads no longer queue behind drawing, so
  the FIFO's fill level, the busy bit and the counters can be read while a frame draws.
- **Which registers the control plane may still write** while the data plane is busy: those
  that no queued command depends on (LEDs, the memory self-test, the display's base when the PC
  really means "now"). The rest need the rule above.
- **Memory uploads** are a third kind of traffic: bulk data to the SDRAM, ordered against the
  draws that sample it. Simplest is to keep `MEM_DATA` and make it reachable from the stream.

### 5. A command FIFO

What it would be:

- **Where.** Block RAM first: a deeper version of the byte FIFO that is there, 16 to 32 KB. A
  ring in the SDRAM later, if whole frames or lists that are run more than once are wanted;
  that is direction (c) above growing out of direction (b).
- **What it holds.** Bytes as they arrive, parsed at its output. Parsing at the input would
  save nothing and would put the decoder in front of the buffer that protects it from the wire.
- **Packets, as a first sketch** (one header byte for the kind, then a count):

  | Packet | Holds |
  | --- | --- |
  | STATE | register number and value, one or several |
  | VERTICES | format mask, first index, count, the vertices packed to the mask |
  | INDICES | topology and culling, count, one byte an index; a new packet is a restart |
  | DRAW RANGE | topology, first index, count: consecutive vertices without sending indices |
  | TRIANGLE | one triangle in the `unindexed` format, as today |
  | FENCE | a number that comes back when the packet is reached |
  | FLIP | show a surface at the next vertical blank, then go on |
  | MEMORY | address, count, words for the SDRAM |

- **What it removes from the list of rough edges above:** the implied vertex format (1), drawing
  as a side effect (3), 7 bytes a state change (5), flow control by replies (6). The
  buffer's size (4) is a separate question.

### What to measure before building any of it

1. The sliding window in the library, on strips with attributes. One afternoon, no new bitstream,
   and it says whether flow control is what holds that case back.
2. A frame of the demo split by kind of byte: state, vertices, indices, headers. It says what
   packing is worth for real scenes, as against the bench's grid.
3. The FPGA's busy time split into assembly and setup against pixels (two more counters). It
   says what two parameter lists would give, and where the limit is once the wire is faster.
