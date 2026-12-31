# From a register bus to a data plane: notes

*Written on 2026-12-20 as the last part of [command-stream.md](../command-stream.md), when the serial line was the only link; moved here on 2026-12-30. Of its ideas, the overlap of setup and drawing, two
parameter lists and a deeper FIFO behind a faster link are built. Packets, fences, credits and a command FIFO are not.*

Ideas written down on 2026-12-20, after the question whether register writes are still the right
border between the PC and the FPGA. Nothing here is decided or built. Where a statement rests on
a measurement it says so; the rest is reasoning from the code.

## Where things stand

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

## 1. Submission and execution are coupled

How it is: there is one register bus and one master on it, the host bridge. A write to the
rasteriser is not answered until the triangle before it has been drawn, and while the bridge
waits, everything else waits behind it in the 4,096-byte FIFO between the UART and the bridge.

What follows from that:

- **Nothing overlaps.** *(Until 2026-12-29. Since then the next triangle's vertices are taken and it
  is set up while one is drawn: the first two ideas below, [hist/2026-12-29-setup-overlaps-drawing.md](../hist/2026-12-29-setup-overlaps-drawing.md). Since 2026-12-30 the one after that is assembled meanwhile, too: [hist/2026-12-30-setup-in-two-stages.md](../hist/2026-12-30-setup-in-two-stages.md). A change of state
  still waits for everything before it.)* A vertex load for the next batch waits for the current triangle's
  pixels, though it only needs the vertex buffer's write port. Primitive assembly and setup of
  triangle n+1 wait for the pixels of triangle n, though they need neither the SDRAM nor the
  inner loop. Setup is the larger part of a small triangle: about 320 clocks with every
  attribute on (assembly 25 to 120, edge setup about 150, attribute setup 28 and 6 for each
  attribute after the first; about 2,000 before 2026-12-21, when attribute setup divided, 250
  clocks an attribute: [attribute-reciprocal.md](attribute-reciprocal.md)), so setup alone allows about 260,000 such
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

## 2. Flow control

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

## 3. The data format is the bus format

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

## 4. A control plane and a data plane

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

## 5. A command FIFO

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
  | TRIANGLE | one triangle in the `unindexed` format, as it was until version 3 |
  | FENCE | a number that comes back when the packet is reached |
  | FLIP | show a surface at the next vertical blank, then go on |
  | MEMORY | address, count, words for the SDRAM |

- **What it removes from the list of rough edges in [command-stream.md](../command-stream.md):** the implied vertex format (1), drawing
  as a side effect (3), 7 bytes a state change (5), flow control by replies (6). The
  buffer's size (4) is a separate question.

## What to measure before building any of it

1. The sliding window in the library, on strips with attributes. One afternoon, no new bitstream,
   and it says whether flow control is what holds that case back.
2. A frame of the demo split by kind of byte: state, vertices, indices, headers. It says what
   packing is worth for real scenes, as against the bench's grid.
3. The FPGA's busy time split into assembly and setup against pixels (two more counters). It
   says what two parameter lists would give, and where the limit is once the wire is faster.

## How other machines do it

*(From [command-stream.md](../command-stream.md), 2026-12-30.)*

| System | Command model | Vertices |
| --- | --- | --- |
| This design | Register writes; a block of words to one register | 256-entry post-transform vertex buffer, 8-bit indices, list/strip/fan |
| 3dfx Voodoo 1 | Registers: start values and gradients, `triangleCMD` draws. PC does setup | none |
| 3dfx Voodoo 2, Banshee | The same registers plus a setup engine (`sVx`, `sARGB`, ..., `sDrawTriCMD`) and a command FIFO of packets: a header with a register mask or vertex layout, then the data | per-packet vertex stream with strips and fans; no indices |
| N64 | Display lists of 64-bit commands. The RSP microcode's `G_VTX` loads vertices into a buffer of 16 or 32 (more in some microcodes), `G_TRI1` draws by index; the RDP's triangle commands carry edge and gradient coefficients | closest to ours: small indexed vertex buffer, setup before the rasteriser |
| PlayStation | `GP0` packets: the opcode byte says primitive type and which attributes follow | in the packet, no sharing |
| Direct3D 7 and later | Draw calls on vertex buffers with a declared vertex format and 16-bit index buffers; state set separately | buffers in memory, any size |

Possible directions, none decided: (a) keep the register model and regularise it: a vertex format
register, a draw-range register; (b) put a packet layer on the byte stream (a
header with an opcode and a count; state, vertex and index packets), decoded once in front of the
units, as the Voodoo 2's command FIFO does; (c) display lists in the SDRAM that the FPGA runs by
itself, which takes the link out of the frame loop for anything that does not change. What each would take is thought through above.
