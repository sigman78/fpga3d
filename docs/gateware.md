# Design overview

How the gateware is put together: the blocks, the clocks, the way to the memory, and the rasteriser from the vertices to the pixels. Each part has a document of its own with the
arithmetic and the reasons; this one says how they fit together. The diagrams are Mermaid sources in `diagrams/*.mmd`,
rendered to SVG with `make diagrams` (the renderer is optional: `scripts/bootstrap_diagrams.sh`).
Update them in the same commit as a change to the structure they show.

Colours mean the same in every diagram: blue is the 83 MHz system clock, green the 25 MHz pixel
clock, amber the 125 MHz serialiser clock, violet the SDRAM's clock, red the FT232H's 60 MHz, teal is
on both the system and the pixel clock, grey is board-specific code, white is outside the FPGA.

## Blocks and clocks

![System overview](diagrams/system.svg)

`boards/ulx3s/top_ulx3s.sv` holds only what is specific to the board: the PLL, the pins and the
DVI output stage (TMDS encoders and serialisers). Everything else is `rtl/vgafpga_core.sv`, which
knows nothing about the board and is simulated whole in `sim/cocotb/test_core.py`, with the test
playing both the PC and the monitor.

The picture is either the framebuffer or the built-in test pattern: 320x240 pixels of 16 bits
(RGB565) in the SDRAM, each shown as 2x2 pixels on the 640x480 display. After a reset
`rtl/video/start_screen.sv` writes a picture with the project's name into the framebuffer at address 0,
which takes about a millisecond, and turns it on:

![The start screen](start-screen.png)

From then on it is memory like any other, and what a program draws goes over it. The test pattern needs no memory. It is
there with the framebuffer turned off, and stays on the screen if the SDRAM does not start. The display side
(`rtl/video/fb_display.sv`) says which framebuffer line it will need next, two display lines
ahead; the system side (`rtl/video/fb_fetch.sv`) reads that line from the SDRAM into one half of
a two-line buffer while the display shows the other half. 320 reads take about 350 system
clocks of the 5300 there are in two display lines, so a line is never late unless the memory is
kept from the display; if one ever is, `FB_STATUS` says so.

## Clocks, resets and crossings

![Clocks and resets](diagrams/clocks.svg)

One PLL makes every clock from the board's 25 MHz oscillator. The system clock is 83.3 MHz
(500 MHz / 6), which leaves place and route some room; `SYS_DIV=5` in the Makefile makes it 100 MHz,
and then the SDRAM clock's phase has to be measured again. `clk_sdram` goes to the SDRAM's
clock pin and nowhere else; its delay against `clk_sys` sets when the chip samples its inputs and
when its read data comes back (`boards/ulx3s/sdram_pads.sv`, measured by `scripts/sdram_scan.py`).

Each clock domain has its own reset, released in step with that clock by a `reset_sync`.

A signal may only enter a domain through one of the crossings drawn as dotted lines:

| Crossing | How it is made safe |
| --- | --- |
| vsync, pixel clock to system clock | registered at the source, then a two-flop `sync_ff`; the system side counts its rising edge |
| "fetch this line", pixel clock to system clock | `rtl/common/cdc_event.sv`: the sender flips a level and holds the line's data still; the receiver synchronises the level and takes the data when it sees the change |
| pixels, system clock to pixel clock | a RAM written on one clock and read on the other (`rtl/common/ram_dual_clock.sv`); the two sides are never in the same half of it |
| framebuffer on/off, system clock to pixel clock | a two-flop `sync_ff` |
| TMDS symbols, pixel clock to serialiser clock | both clocks come from the same PLL at a ratio of 5; the serialiser loads in the middle of the pixel (`rtl/video/tmds_serializer.sv`) |
| the FT232H link's bytes, 60 MHz to system clock and back | a FIFO for each direction (`rtl/common/fifo_async.sv`), whose counters cross in Gray code |
| buttons and the serial input | two-flop synchronisers (`sync_ff`, and inside `uart_rx`) |

## Who uses the SDRAM

![Memory path](diagrams/memory.svg)

Thick arrows are valid/ready streams: a word moves in a clock in which the sender says valid and
the receiver says ready. The register bus is one access at a time, and a target may make the
bridge wait; that is how a memory access from the PC takes as long as the SDRAM needs.

The start screen's writes go the PC's way, while the PC waits. Five users share the controller through `rtl/mem/mem_arbiter.sv`. When more than one asks, the
lowest port wins: the display, which has a deadline, then the self-test, then the PC, then the
2D accelerator, then the rasteriser. The arbiter remembers which port each read came from, so
every answer goes back to whoever asked. While a self-test runs, the PC's accesses wait, so that
nothing changes the memory between the test's two passes; they also wait while either drawing
unit draws, so the PC reads back what a command drew without asking whether it has finished.
The two drawing units take turns: a register write to one waits while the other is busy, so
what the PC sends is drawn in the order it was sent.

The controller (`rtl/mem/sdram_ctrl.sv`) takes one request per word and leaves the row it used
open. A request for the same row (512 words) goes straight onto the pins (whether it is the
same row as the request before comes with the request, one bit, worked out a register stage
earlier in `rtl/mem/mem_same_row.sv`: the open row is always the row of the request before),
so a run of nearby addresses moves a word per clock, reads and writes mixed; a request for another row costs
several clocks while one row is closed and the other opened. The arbiter suits this: a user that
keeps asking keeps the controller until a lower port asks. The in-FPGA self-test now passes
over all 32 MB in 0.42 s, 80 million words a second.

The controller's timing rules are proven in clocks, worked out from the datasheet's nanoseconds
for one clock speed, CAS latency and read delay at a time; so a proof holds for those numbers
only. `formal/sdram_ctrl.sby` has four sets, one of them the board's (83.33 MHz, CAS latency 2,
read data 6 clocks after the READ), and the simulation runs at the board's numbers too, with
the pin registers in between (`sim/cocotb/tb_sdram.sv`, `PADS`). A change of `SYS_DIV` or of
the read delay wants the same change there.

The `pipe_reg` stages add nothing to what the design does. They are there so that the
logic between two flip-flops fits in the clock's 12 ns: after a FIFO's block RAM, whose
output arrives late; after the PC's memory requests, which come out of the bus
address decode late; in front of the controller, whose "ready" depends on which row
the request is for; and at the drawing units' ways out. Each has two words of storage, so it still passes a word per clock although
neither side sees the other's signals within a clock.

Some signals are flip-flops for the same reason, where a comparison would say the same: "a
refresh is due" in the controller (set in the clock the counter gets there), the display
fetch's request (set at a line's start, cleared with its last read), the self-test's. Each
decides who gets the memory, and so stands at the start of a long way. The controller loads
its address and data pins in every clock in which a row is open, with what a READ, WRITE or
PRECHARGE would need, and only the command waits for the decision whether there is one. The
arbiter notes the port of every request and keeps the note only for a read. The texture
cache starts a fetch from the miss as it was a clock ago. What else was done for the clock, and how such paths are found: [timing-notes.md](timing-notes.md).

The register bus has two register stages of its own in `rtl/vgafpga_core.sv`. An access, and
which target it is for, goes to the targets out of flip-flops; a target takes it in one clock,
and the bridge gets the answer from flip-flops in the next. So neither the address decode with
the way across the chip, nor the choice among every register's read value, has to fit in a clock
with anything else. An access takes three clocks where nothing makes it wait; the serial line
needs 280 for one byte, the FT232H link about 11 for a word of a block.

Two host ports share that bus, the serial line's and the FT232H link's, each with a command bridge of its own:
`rtl/host/host_arbiter.sv` hands it from one to the other between two accesses ([ft232h-link.md](ft232h-link.md)).

Register addresses are listed at the top of `rtl/host/sys_regs.sv`, `rtl/mem/mem_regs.sv`,
`rtl/mem/mem_bist.sv`, `rtl/video/fb_regs.sv`, `rtl/blit/blit_regs.sv` and
`rtl/rast/rast_regs.sv`, and the wire format of the host link in `rtl/host/host_bridge.sv`.

## The 2D accelerator

`rtl/blit/blitter.sv` draws into surfaces: rectangles of 16-bit pixels anywhere in the SDRAM,
one word per pixel, line after line. The framebuffer is one such surface; others hold pictures
to copy from, or a second page to draw while the first is shown. Three commands:

| Command | What it does |
| --- | --- |
| FILL | a rectangle of the destination surface gets one colour (a clear is a fill of all of it) |
| BOX | its outline, one pixel thick |
| COPY | it gets the pixels of a rectangle of the same size in the source surface; optionally, source pixels of a key colour are left out |

The PC sets the registers (surfaces, rectangle, colour) and writes the command; a register write
during a command waits for it, so commands are simply sent one after another.
`sw/host/gfx.py` wraps this as `fill`, `box`, `clear` and `copy`.

What a command means, down to the order of the memory accesses, is defined by a Python model,
`sim/models/blit_model.py`. The tests give the same register writes to the model and to the
hardware and compare every memory access (`sim/cocotb/test_blitter.py`); on the board,
`python sw/host/gfx.py check` does the same with the real SDRAM, comparing its contents.

Inside (`rtl/blit/blit_engine.sv`):

- **Clipping.** The rectangle may hang over any edge of the surface, or lie outside altogether;
  only the part inside is drawn. `rtl/blit/blit_clip.sv` does this for one axis and is proven
  pixel by pixel (`formal/blit_clip_check.sv`): a pixel is drawn exactly if it was asked for and
  is on the surface.
- **Addresses.** Two multiplications per rectangle give the address of its first row in each
  surface (row times width); after that, each row is one addition away from the last.
- **Rows.** A fill writes a row as one run of requests, a word per clock. A copy reads the whole
  row into a line buffer (a block RAM of 1024 pixels) and then writes it, so that source and
  destination may overlap; it goes through the rows from the bottom up when it copies downwards,
  for the same reason. Reads are not waited for one by one: all of a row's requests may be out
  before the first answer is back.

A 320x240 clear takes about 0.9 ms, a copy of that size about 1.9 ms.

## The rasteriser

`rtl/rast/rasteriser.sv` draws triangles with a depth buffer: of all the triangles that cover a
pixel, the nearest one shows, whatever order they were drawn in. A triangle has one colour, or a
colour at each vertex with the colours in between filled in (smooth, or Gouraud, shading), and
one or two textures, lit by that colour.

The work is split between the PC and the FPGA:

- **The PC** transforms, clips and lights the vertices, and sends them in batches: up to 256
  vertices, each once, into the FPGA's vertex buffer, and then the indices of the triangles
  (`sw/host/gpu.py` for meshes of any size, on top of `sw/host/raster.py`; [graphics-api.md](graphics-api.md)).
- **Triangle setup** does what needs division once per triangle. It makes the parameter
  list, 16-bit numbers for the drawing to go by: 25 for a triangle of one colour, 18 more with
  shading, 12 more with a texture, 6 more in perspective, 1 more with mip levels, 12 more with a second texture, 6 more with vertex alpha.
- **The engine** does what happens per row and per pixel: additions, and one division per pixel for textures.

On the PC, from a draw call to a batch:

![From a draw call to the FPGA](diagrams/draw-calls.svg)

In the FPGA, from vertices and indices to the parameter list. This goes on while the triangle
before is drawn, and has two stages with a triangle in each:

![Triangle setup](diagrams/setup.svg)

And from the parameter list to the memory, pixel by pixel:

![Inside the rasteriser](diagrams/raster.svg)

| Part | In short | All of it |
| --- | --- | --- |
| Commands | registers; a write waits only for what it depends on | [command-stream.md](command-stream.md) |
| Triangle setup | exact edges, gradients by one reciprocal a triangle | [triangle-setup.md](triangle-setup.md) |
| Textures | read from the SDRAM through a cache of 1,024 blocks of 64 texels, in Morton order; one texture unit that a pixel visits up to four times | [texturing.md](texturing.md) |
| Colour, alpha, fog, blending | 8 bits a part until the last step | [colour-and-alpha.md](colour-and-alpha.md) |
| What there is and what there is not | a checklist | [gpu-spec.md](gpu-spec.md) |

### Triangles and pixels

**What a triangle is to the hardware.** One long edge, from the top vertex to the bottom one,
and on its other side two short edges, one after the other. Row by row, the pixels between the
long edge and the short edge of the moment are drawn, walking away from the long edge: to the
right if it is the left edge, to the left if it is the right one. The parameter list has the
first row, the number of rows along each short edge, the three edges, and then the attributes that
are interpolated across the triangle, each as: the value at the first pixel, what is added per row, what is added per pixel.
Starting every row at the same edge is what makes one set of numbers do for the whole triangle:
along one straight edge the value changes by the same amount every row.

**Which pixels.** Those whose centre is inside the triangle. A centre exactly on an edge counts
for a left edge or a horizontal top edge and not otherwise, so two triangles that share an edge
never draw a pixel twice and never leave one out. Vertex positions are rounded
to sixteenths of a pixel once, and from there on nothing is rounded: an edge's position is a whole
pixel plus a remainder in units of 1/d pixel, and a step adds a whole number and n/d
(`rtl/rast/rast_edge.sv`, proven in `formal/rast_edge_check.sv`). The tests check the result against edge
equations in exact arithmetic for every pixel, and draw sheets of triangles in which every pixel of
the surface must be written exactly once (`sim/cocotb/test_raster_model.py`).

So which pixels a triangle has is laid down to the last bit, and the values in them to a tolerance, as in graphics hardware in general.

**Depth.** 16 bits per pixel in block RAM, one word for each framebuffer pixel
(`rtl/rast/rast_depth.sv`): 75 block RAMs of 1024 words. Clearing writes the same address of all
75 at once, so it takes 1024 clocks, not 76,800. Across a triangle the depth is a plane: the PC derives it from 1/z, which
changes evenly across the screen, so a constant gradient is exact for perspective too. Depth test and depth write are two mode bits; `RAST_DEPTH` has the compare function
(less, equal, greater, a bit each), the clear value, and "depth only", for a pass that lays down depths first.

**Scissor rectangle.** Triangles draw only inside a rectangle of the surface (`RAST_SCISSOR_MIN`, `RAST_SCISSOR_MAX`). It costs nothing in the pipeline: the walk over a triangle's rows steps over
rows and pixels that are off the surface anyway. The depth clear and the 2D unit take no notice of it.

### Inside the engine

`rtl/rast/rast_engine.sv`. Per row, four clocks of preparation, in which the edges
step on. Then one pixel per clock goes to the **depth test**: ask the depth buffer (three clocks), compare. What does not pass ends there: a hidden pixel costs one clock, no
texel and no memory access. What passes goes into a FIFO of 16 pixels with its interpolants, and from that into a pipeline of 43 stages,
once for each visit to the texture unit:

| Stages | |
| --- | --- |
| 0 to 20 | divide for u and v, and choose the mip level; beside it, the vertices' colour |
| 21 to 24 | split u and v into texel numbers and fractions; the queue in which pixels wait for the cache |
| 25 to 29 | where the four texels are in the memory; ask the cache |
| 30 to 33 | widen the texels to 8 bits a part, bilinear filter, trilinear mix |
| 34 to 36 | combine two textures |
| 37 to 39 | combine with the vertices' colour, and the alphas |
| 40, 41 | alpha test, fog |
| 42 | write the depth, and hand the pixel to `rast_blend.sv`, which blends, dithers, cuts to 16 bits and writes |

- **The stages cannot wait,** so the engine counts the pixels between the start of the pipeline and the exit of the FIFO behind it, and starts no other while that count
  equals the FIFO's size (64: more than the pipeline is long, or it would stop with the FIFO empty). The walk goes on meanwhile until the FIFO behind the depth test is full: hidden pixels and the
  preparation of rows cost nothing while pixels in front of them take two clocks or more.
- **The depth is read early and written late,** which is allowed because no two pixels of one place are ever in the engine together.
- **What a pixel has from the start and needs again after the division** (depth, address, dithering number: 41 bits) waits in a small memory, `rtl/common/delay_line.sv`: written in every clock, read at
  the place written so many clocks ago. Only the bit "there is a pixel" goes from stage to stage.
- **A pixel without a texture** goes the same way and asks the cache for nothing. One without perspective divides by a power of two.

**When a texel is not in the cache**, the pixels behind it must wait, and they must stay in
order (two triangles' pixels at the same place must be written in the order they were drawn).
There is one place in the pipeline where pixels can wait: a queue between the division and the
cache (`rtl/rast/rast_queue.sv`). It gives a pixel out to the cache but keeps it until the
cache has answered; if the answer is "not here", the pixel and the few behind it that are
already on their way are dropped from the stages, the cache fetches the block, and the queue
gives the same pixels again, from the one that missed. Nothing overtakes anything, so nothing
has to be put back in order afterwards. Meanwhile the walk and the division go on and fill the
queue (it has room for the same 64 pixels), and the pixels drawn before the miss wait in the
FIFO: the fetch has the memory to itself for its 64 reads, and the writes then leave in one go.

**Blending** reads what is in the memory, in batches: up to 56 pixels are read, then all are written, because the SDRAM loses clocks at every change between the two. The memory's answers carry no
name and two units read, this one and the texture cache, so `rasteriser.sv` never lets both have reads on the way.

**The next triangle** is set up while this one is drawn. The engine takes a copy of what it needs
of the parameter list when it starts, and from then on the list belongs to the next triangle. That one,
once set up, waits in the list until everything of this one is in the memory. And while it is set up or waits, primitive
assembly makes the words of the one after it, in the other half of the small memories that setup reads them from.
So three triangles can be on their way. The render state never changes under a triangle, since a write to it waits for all three, and nothing of it has to be kept twice.

**Counters.** Six registers count triangles, pixels that the walk sent off, pixels written, blocks of texture fetched, clocks busy, and of those the clocks spent waiting for the
cache. `Raster.stats()` reads them. The first four are exact and the reference model has them too, so the tests compare them.

## The model, the tests and the rules between modules

As for the 2D accelerator, a Python model defines what is drawn (`sim/models/raster_model.py`),
the tests compare every memory write of the hardware with it (`sim/cocotb/test_rasteriser.py`),
and `python sw/host/raster.py check` does the same on the board with random triangles. The model's triangle setup is itself held against
the same arithmetic in fractions (`sim/models/exact_setup.py`, which takes nothing from the model).

A module's proof holds for users that keep to its rules: the proof
assumes them. Whether the design's own users keep them is another question, and the proof of
the module cannot answer it. So each such rule is one line, an instance of
`rtl/common/promise.sv` with a name that says what it is: an assumption in the proof, a check
in every simulation (the simulation stops in the clock the rule is broken and names the
instance), and nothing in the hardware.

```
promise never_over_full (.clk, .rst, .kept(!(in_valid && f_count == DEPTH)));
```

There are 25 of them, in the pixel queue, the texture cache, the depth buffer, the edges' stepper, the units of triangle setup, the divider, the deep FIFO, the FT232H link, the 2D
clipping and the SDRAM controller. The engine says two things of itself in the same way, as plain assertions: the pixel FIFO, which cannot say no, is never given a pixel when
full; and no depth is read while a write to the same place is on its way. A third is in the memory
arbiter: an answer from the controller only when a read is waiting for one.

## The PC's side of the link

How long a drawing takes is nothing the PC can work out beforehand. On the serial line, which has no flow control, `sw/host/hostlink.py` therefore goes by
bytes: the FIFO cannot hold more than has been sent since the
last reply, so before more than 4000 bytes would be out without one, the link asks for one. The FT232H link makes the PC wait by itself.
A read that does not finish (Ctrl-C while the PC waits for the reply, or a reply that comes
short) leaves its reply on the line, where the next read would take it for its own; the link
notes that, and before its next command waits out a pause and throws away what has arrived.

## What it takes

Block RAMs: 75 for the depth buffer, 68 for the texture cache (64 for the words, 4 for which
block is where), 4 for the pixel queue, 16 for the FT232H link's FIFO, and 12 for the rest: the vertex buffer, the serial line's FIFO, line buffers. That is 175 of the chip's 208.
Logic, multipliers and speed: [performance.md](performance.md).
