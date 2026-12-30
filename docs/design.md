# Design overview

How the gateware is put together today. The diagrams are Mermaid sources in `diagrams/*.mmd`,
rendered to SVG with `make diagrams` (the renderer is optional: `scripts/bootstrap_diagrams.sh`).
Update them in the same commit as a change to the structure they show.

Colours mean the same in every diagram: blue is the 83 MHz system clock, green the 25 MHz pixel
clock, amber the 125 MHz serialiser clock, teal is on both the system and the pixel clock, grey
is board-specific code, white is outside the FPGA.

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
(500 MHz / 6). It was 100 MHz until the 2D accelerator made that a tight fit for place and
route; `SYS_DIV=5` in the Makefile brings 100 MHz back, together with a new measurement of the
SDRAM clock phase (`docs/hist/` has the story). `clk_sdram` goes to the SDRAM's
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
| buttons and the serial input | two-flop synchronisers (`sync_ff`, and inside `uart_rx`) |

## Who uses the SDRAM

![Memory path](diagrams/memory.svg)

Thick arrows are valid/ready streams: a word moves in a clock in which the sender says valid and
the receiver says ready. The register bus is one access at a time, and a target may make the
bridge wait; that is how a memory access from the PC takes as long as the SDRAM needs.

Five users share the controller through `rtl/mem/mem_arbiter.sv`. When more than one asks, the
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

The three `pipe_reg` stages add nothing to what the design does. They are there so that the
logic between two flip-flops fits in a 10 ns clock (the design's own target; the board now
gives it 12): the first after the FIFO's block RAM, whose
output arrives late; the second after the PC's memory requests, which come out of the bus
address decode late; the third in front of the controller, whose "ready" depends on which row
the request is for. Each has two words of storage, so it still passes a word per clock although
neither side sees the other's signals within a clock.

Some signals are flip-flops for the same reason, where a comparison would say the same: "a
refresh is due" in the controller (set in the clock the counter gets there), the display
fetch's request (set at a line's start, cleared with its last read), the self-test's. Each
decides who gets the memory, and so stands at the start of a long way. The controller loads
its address and data pins in every clock in which a row is open, with what a READ, WRITE or
PRECHARGE would need, and only the command waits for the decision whether there is one. The
arbiter notes the port of every request and keeps the note only for a read. The texture
cache starts a fetch from the miss as it was a clock ago. With these, eight placements of
the design reach 88.8 to 96.4 MHz; before, 82.1 to 87.1, four of them below the clock
(`make seeds` places eight and prints each one's slowest path).

The register bus has two register stages of its own in `rtl/vgafpga_core.sv`. An access, and
which target it is for, goes to the targets out of flip-flops; a target takes it in one clock,
and the bridge gets the answer from flip-flops in the next. So neither the address decode with
the way across the chip, nor the choice among every register's read value, has to fit in a clock
with anything else. An access takes three clocks where nothing makes it wait; the serial line
needs 280 for one byte, the FT232H link about 11 for a word of a block.

Two host ports share that bus, the serial line's and the FT232H link's, each with a command bridge of its own:
`rtl/host/host_arbiter.sv` hands it from one to the other between two accesses (`docs/ft232h-link.md`).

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
it can show a texture, a picture stretched over it, lit by that colour.

The work is split between the PC and the FPGA where the arithmetic changes character:

- **The PC** transforms, clips and lights the vertices, and sends them in batches: up to 256
  vertices, each once, into the FPGA's vertex buffer, and then the indices of the triangles
  (`sw/host/gpu.py` for meshes of any size, on top of `sw/host/raster.py`; `draw-calls.md`).
- **The FPGA's triangle setup** does what needs division once per triangle. It makes the parameter
  list, 16-bit numbers for the drawing to go by: 25 for a triangle of one colour, 18 more with
  shading, 12 more with a texture, 6 more if the texture is to be in perspective, 1 more if it is
  to be drawn from its mip levels, 12 more with a second texture.
- **The FPGA's drawing** does what happens per row and per pixel: additions, and for a texture one
  division per pixel.

(`command-stream.md` has the registers and formats, `vertex-buffer.md`, `edge-setup.md` and
`attribute-setup.md` the setup. At first the PC sent the finished parameter list; that and a format with three vertices for each triangle went on 2026-12-30.)

The way of a triangle, in three pictures. On the PC, from a draw call to a batch:

![From a draw call to the FPGA](diagrams/draw-calls.svg)

In the FPGA, from vertices and indices to the parameter list. This goes on while the triangle
before is drawn, and has two stages with a triangle in each:

![Triangle setup](diagrams/setup.svg)

And from the parameter list to the memory, pixel by pixel:

![Inside the rasteriser](diagrams/raster.svg)

**What a triangle is to the hardware.** One long edge, from the top vertex to the bottom one,
and on its other side two short edges, one after the other. Row by row, the pixels between the
long edge and the short edge of the moment are drawn, walking away from the long edge: to the
right if it is the left edge, to the left if it is the right one. The parameter list has the
first row, the number of rows along each short edge, the three edges, and then the attributes that
are interpolated across the triangle (depth; with shading also red, green, blue; with a texture
also the texture coordinates, u and v), each as: the value at the first pixel, and its gradients:
what is added per row, what is added per pixel.

Starting every row at the same edge is what makes one set of numbers do for the whole triangle:
along one straight edge the value changes by the same amount every row. (An earlier version cut
the triangle into two trapezoids and sent each with all its numbers; this one needs fewer bytes
for a triangle with depth and colour than that one needed with depth only.)

**Which pixels.** Those whose centre is inside the triangle. A centre exactly on an edge counts
for a left edge or a horizontal top edge and not otherwise, so two triangles that share an edge
never draw a pixel twice and never leave one out. To make that exact, vertex positions are rounded
to sixteenths of a pixel once, and from there on nothing is rounded: an edge's position is a whole
pixel plus a remainder in units of 1/d pixel, and a step adds a whole number and n/d
(`rtl/rast/rast_edge.sv`, proven in `formal/rast_edge_check.sv`: after a step the position has
grown by exactly step + n/d). The tests check the result against the plain statement, edge
equations in exact arithmetic for every pixel, and draw sheets of triangles in which every pixel of
the surface must be written exactly once (`sim/cocotb/test_raster_model.py`).

**How precise.** One rule for whatever makes a triangle's parameter words: the edge parameters are exact, always; each of the three quotients
by the triangle's area that the words of an interpolated attribute (depth, colour, texture) are
made of is within 1 in the last bit of its 16.16 form of the exact quotient; for a triangle
thinner than a pixel nothing is promised about the interpolated attributes. (Until 2026-12-21
the rule was "the words within 1 of the exact ones". The start word and the gradient per pixel
still are. The gradient per row is a quotient plus the long edge's whole step times the gradient
per pixel, so it is as far off as those two make it: `attribute-reciprocal.md`.) Such a triangle's gradients are a difference divided by next to nothing, it has a few
pixels or none, and a gradient is applied over part of a pixel only. "Exact" is the same arithmetic
in fractions and whole numbers of any size (`sim/models/exact_setup.py`, which takes nothing from the model); the tests
hold the model to the rule with it, and the hardware to the model. The
FPGA divides by multiplying with a 34-bit reciprocal of the area, and a quotient of its is the
exact one or the whole number next to it towards 0. This is
the split that graphics hardware in general makes: which pixels is laid down to the last bit, the
values in them to a tolerance.

**Depth.** 16 bits per pixel in block RAM, one word for each framebuffer pixel
(`rtl/rast/rast_depth.sv`): 75 block RAMs of 1024 words. Clearing writes the same address of all
75 at once, so it takes 1024 clocks, not 76,800. Across a triangle the depth is a plane, so its
gradient per pixel is a constant (16.16 fixed point). The PC derives depth from 1/z: that is what
changes evenly across the screen, so the constant gradient is exact for perspective too.

The depth state is two mode bits and a register. `RAST_MODE` bit 0 turns the depth test on and
bit 1 the depth write. `RAST_DEPTH` has the depth compare function, three bits: a pixel passes if
its depth is (bit 16) less than, (bit 17) equal to, (bit 18) greater than the buffer's value, which
gives the usual eight from never to always; after reset it is less, the nearer pixel wins. It has
the depth clear value, which is what a clear writes (after reset 0xFFFF, the farthest), and bit 19,
depth only: a pixel that passes writes its depth and not its colour, for a pass that lays down
depths first. `Raster.depth(test, write, func, only)` and `Raster.clear_depth(value)` set them. In
the pipeline it is one more comparison for equality beside the one there was, and a three-way
choice.

**Scissor rectangle.** Triangles draw only inside a rectangle of the surface:
`RAST_SCISSOR_MIN` has its left column and top row, `RAST_SCISSOR_MAX` the first column and row
beyond it (`Raster.scissor(x0, y0, x1, y1)`; after reset, and with `scissor()`, it is the whole
surface). It costs nothing in the pipeline: the walk over a triangle's rows already steps over
rows and pixels that are off the surface, and now does so for those outside the rectangle. The
depth clear and the 2D unit take no notice of it. `raster.py demo` has a window in its upper
left that shows it, with a sign in it whose texture is clamped four ways in turn.

**Colour.** With shading, red, green and blue are interpolated like the depth
(`rtl/rast/rast_attr.sv`, one for each attribute), with 8 whole bits each. The memory has 5, 6 and
5 bits. Cutting the lower bits off shows as bands on a smooth slope, so there is **dithering** (a
mode bit): before the cut, each pixel gets a small number added that depends on where it is, from a
4x4 pattern. An area whose colour lies between two of the memory's colours then comes out as a fine
mix of the two, in the right proportion. The proportion is taken on the memory's scale, on which
255 is the largest colour, 31 (for green 63): a 32nd of the part (a 64th) is taken off before the
pattern's number is added. A colour that the memory holds exactly then has nothing left below the
cut, and stays one colour in every pixel: a triangle of one colour, or a texel that is not
filtered, is not speckled.

**Texture.** A picture of up to 256×256 texels, 16 bits each like the framebuffer's pixels.
Its width and its height are each a power of two, and need not be the same: 128×16, 4×64, 256×1.
Textures live in the SDRAM, at any address that is a multiple of 64, as many as fit; the PC
puts them there. u and v count in texels and wrap around at the texture's width and height, so
a texture repeats. Or, a bit each for u and v (`RAST_TEX_SIZE` bits 11 and 12), they are
**clamped**: beyond an edge a pixel gets the texel at that edge, and bilinear filtering near an
edge does not mix in the opposite one. That is what a sprite, a sign or a sky wants. The
per-pixel division gives u and v as signed numbers of 20 bits for this (it gave the lowest 12,
which is all that wrapping needs), and one stage after it a clamped coordinate whose whole
part is below 0, or at the level's last texel or beyond, becomes that edge's texel with a
fraction of 0. Nothing later in the pipeline knows about it: the neighbour that filtering
reads is still the next texel, wrapped, and weighs nothing.

A pixel needs its texels within a few clocks, every clock, and the SDRAM takes several clocks
for a word and has other customers. So the rasteriser keeps copies of the parts of the textures
that it has used in block RAM, a **texture cache** (`rtl/rast/rast_cache.sv`), and fetches a
part from the SDRAM when a pixel needs one that is not there. A part is a block of 64 words,
which the SDRAM reads in one go (they are in one of its rows). The cache keeps 1024 blocks, as
many as the largest texture has (without its mip levels); which block is where is decided
by the lowest 10 bits of the block's number, so each block has one place it can be in, and two
blocks that want the same place push each other out (a "direct-mapped" cache, the simplest
kind). Going from one texture to another costs nothing: blocks of all of them are in the cache
side by side.

**Where textures go.** Two blocks want the same place when their numbers differ by a multiple
of 1024, which is 65,536 words: exactly what textures at round addresses, 0x40000 and 0x50000,
do to each other, block for block. Blocks whose numbers follow each other never do. So the
PC's library puts textures one right after the other (`Textures` in `raster.py`): up to 1024
blocks' worth of them then have a place each, whichever are drawn together. With more than
that, some share a place and are fetched again when both are in use; it is slower and never
wrong. `sim/models/cache_study.py` counts the fetches of a frame for caches of several sizes
and kinds, with the reference model (`CachedRasterModel`, which fetches the same blocks in the
same order as the hardware). What it showed: size and placement decide; a cache with two places
for each block (2-way) of the same size fetches nearly as often as the simple one.

For a block to be worth fetching, its 64 words should be texels that are needed together. So a
texture is not stored row after row but in **Morton order**: a texel's place is made of the bits
of u and v in turn (u's lowest bit, v's lowest, u's next, ...). Every run of 4 words is then a
2×2 square of the picture, every run of 16 a 4×4 square, and every block of 64 an 8×8 square.
The PC puts the words in that order (`texture_words` in `raster.py`), and for the FPGA the
place is wiring. A patch of 16×16 texels then touches 9 blocks, where row after row it would
touch 17 to 21.

**Textures that are not square.** The bits of u and v can take turns only as long as both have
bits left. In a texture that is wider than high they do so for as many bits as the height has,
and the width's other bits follow above (and the other way round for one that is higher than
wide). The picture is then a row of squares, one after the other, each in Morton order:

```
64 x 16:   [ 16x16 ][ 16x16 ][ 16x16 ][ 16x16 ]      words 0..255, 256..511, 512..767, 768..1023
```

Nothing is left empty for that: a texture of w × h texels is w × h words, whatever its shape,
and only the texture as a whole is rounded up to a block. A block of 64 words is still a piece
of texels that are needed together: 8×8 where the picture is 8 or more high, 16×4 where it is
4 high, 32×2, and 64×1 for a single row. (The block is 64 words in a row of the memory; it has
no shape of its own, and takes the picture's. That is why the block's size did not have to
change for thin textures.) In the hardware the place is no longer wiring alone: how many bits
take turns depends on the level, so each bit of a place is chosen among up to nine, in a stage
of its own before the cache is asked (stage 25).

**Drawing a texture.** A picture that the rasteriser has drawn is row after row, and so no
texture. For that there is a mode bit: the surface is then in Morton order too, pixel
(x, y) at the surface's address plus the bits of x and y in turn (for as many bits as the
surface's shorter side has, as in a texture; a surface whose sides are powers of two. The
library refuses any other; the registers take one, and count the bits of the shorter side
rounded up, so that its pixels still have an address each, with holes between them). In the
hardware that is one choice at the pipeline's first stage, between row × width + x and those
bits; everything after it, the memory address and the place in the depth buffer, takes
whichever it is given. `Raster.target(texture)` draws into a texture, and
`Raster.make_levels(texture)` then draws its mip levels, each from the one before: a rectangle half
the size, textured with the larger level, filtered. Every pixel's centre then lies exactly where
four texels meet, and bilinear filtering of the four gives their mean.

The cache does not know when the SDRAM changes. Whoever writes texture words there says so
afterwards (`Raster.textures_changed()`, one register bit), and the cache is flushed, which takes
1025 clocks. The library says it by itself where it can: when it has put a texture into the memory
(`Textures.add`), and when the drawing leaves a texture that was drawn into.

**Counters.** Six registers count what the rasteriser does, for finding out where the time
goes: triangles, pixels that the walk sent off, pixels written (the rest failed the depth
test), blocks of texture fetched, clocks busy, and of those the clocks spent waiting for the
cache. One register bit sets them to 0; `Raster.stats()` reads them, and the demo prints them
per frame when it ends. The first four are exact and the reference model has them too, so the
tests compare them; the clocks are checked against the test bench's own count.

Without **filtering** a pixel gets the texel it lies in, which shows as blocks when the texture
is enlarged. With it, the pixel gets the mean of the four texels whose centres surround it,
weighted by how near each is (bilinear filtering; 4 bits of u's and v's fraction are used). All
four are needed in the same clock, so the cache is four memories, one for each combination of
even and odd u and v, which in Morton order are an address's lowest two bits: of any four
neighbouring texels, each memory holds exactly one. (Where a level is a single row or column
of texels, the four are two, each twice, and an address's lowest two bits are the lowest two of
u, or of v: the two neighbours are still in two different memories.) The four may be in up to
four different blocks. The texture's colour is then multiplied by the triangle's, part by part, so a texture
can be lit; white leaves it as it is.

**Perspective.** Interpolating u and v evenly across the screen, like the colours, is exact for a
triangle facing the viewer and wrong for one seen at an angle: its far end takes fewer pixels
than its near end, so equal steps on the screen are not equal steps on the surface, and the
texture bends along the line where two triangles meet. What does change evenly on the screen is
u/w, v/w and 1/w, with w the distance from the eye. So the PC sends those (called S, T and Q;
`ws=` in `raster.py`), the FPGA interpolates them like every other attribute, and each pixel gets
u = S / Q and v = T / Q (`rtl/rast/rast_persp.sv`).

Only the ratios matter, so the PC scales all three by one factor per triangle, such that Q is
2^31 at the vertex nearest the eye: the division is as precise as Q is. And it is one division
and two multiplications, not two divisions: Q is first shifted left until its top bit is 1 (S
and T by the same amount, which changes nothing about the quotients), 2^31 is divided by its
upper 16 bits (`rtl/rast/rast_recip.sv`: long division, one binary digit per clock, sixteen
clocks, a new one starting every clock), and S and T are multiplied by the result in two of
the chip's multiplier blocks. Four more bits of S and T than the blocks take, 22 in all, are multiplied beside them in LUTs.
The result is the exact quotient rounded down to a sixteenth of a texel when Q is a power
of two. Otherwise a fifth of a sixteenth is added before it is rounded down, a little more than
what the cuts on the way have taken, so that a place on a whole sixteenth stays there (a pixel a texel, at any
distance); and it is one part in 32768 off, which matters from about 500 texels on.

A triangle without perspective takes the same way with Q set to 2^28 by the hardware, which
makes S and T plain u and v and the division one by 1: exact, and one path for both kinds.

**Mip levels.** A texture drawn small has more texels than the screen has
pixels for them. Each pixel then shows whichever texel its centre hits, another one in the next
frame, and the surface sparkles. So a texture can come with mip levels, smaller copies of itself:
half as wide and high (level 1), a quarter (level 2), down to a single texel, each texel the mean
of four of the level before (the PC makes them: `texture_words` in `raster.py`). They follow the
texture in the SDRAM and take a third more room. Each pixel is drawn from the level whose texels
are about a pixel large on the screen, and filtered within that level.

Which level (the level of detail, LOD) is the log2 of how many texels a step of one pixel covers.
Across a flat triangle that number goes with 1 / Q^2: twice as far away a surface is half as large,
and it is also seen at a flatter angle, which halves it once more in that direction. So the LOD is
a number for the whole triangle, the triangle LOD, which triangle setup works out from the texture
coordinates at the vertices (`triangle-lod.md`), minus twice the log2 of Q. The division has that nearly ready: the count of Q's
leading zeros is the whole part of the log2, and the bits below Q's first 1 stand in for the
fraction (right at both ends, 0.086 off in the middle). Three small additions in `rast_persp`, done
while the reciprocal is being divided out, and a shift of u and v by the level at the end. The
triangle LOD is aimed at the triangle's middle; on a floor that fills the view the level is then within
half a level of the exact one for each pixel.

Each level is half as wide and half as high as the one before, but not less than one texel:
64×16 is followed by 32×8, 16×4, 8×2, 4×1, 2×1 and 1×1, and the last level is the longer side's.
Each is in Morton order like the texture, and where a level begins needs no adding up: the
sizes of the levels before it are powers of two, each smaller than the one before, so their sum
is a pattern of bits that depends only on the texture's shape (for a square one, a 1 in every
other bit), of which a level takes the bits above its own size. The
levels are what makes the cache work: without them a texture drawn small is read all over, a
new block for nearly every pixel; with them, neighbouring pixels are neighbouring texels of
some level, and a block serves about 64 pixels.

The level goes by the direction in which the texture is squeezed most. On a floor that is
front to back, and the tiles' joints that run away from the eye are blurred more than they
would need: the price of one level for both directions. The library can move the choice
(`Raster.mip(bias=...)`), and the demo draws its floor one level sharper than the rule.

**Trilinear filtering.** Taking each pixel from the one mip level that fits leaves a line across a
floor wherever the level changes: beyond it the picture is blurrier at once. With mode bit 10 a
pixel is the weighted mean of the two levels around its size, its own level and the next smaller
one, by the sixteenths of a level that the LOD leaves over (they were worked out all along, and
dropped). The texture cache gives four texels a clock, and such a pixel needs eight. So it takes
two places in the pipeline, in two clocks after each other (the walk stays at it), to look up its
texels twice; it is still drawn once. The first visit takes the colour from its own level, and a
stage after the bilinear filter keeps that colour and ends the visit; the second takes the next
level's and is mixed with what was kept. (What is kept is the first colour's share of the mix,
already multiplied by its sixteenths: the second visit only adds its own share.) Pixels stay in
order whatever the cache does, so what was kept is always the colour that belongs to the visit that
comes next. The price is two clocks a pixel, for triangles drawn this way; the rasteriser has the
time (it is idle most of a frame). The triangle LOD is then taken as it is, and not
half a level more as for the nearest level.

**The vertices' colour** is interpolated straight across the screen, as on the graphics chips of the time. On a large triangle seen at an angle that is
not where the texture is, so there is a quality setting (mode bit 14, indexed triangles): the colour and its alpha are then divided per pixel
too (`rtl/rast/rast_persp_color.sv`). The reciprocal of Q is there already, so it takes a shift and a multiplier for each of the four parts, and no
clock a pixel. A linear colour goes the same way, divided by 1. `perspective-colour.md` has all of it.

**A second texture.** A pixel can take its colour from two textures, for light maps, glows, reflections or
detail: with mode bit 13 a triangle has a second pair of texture coordinates, and `RAST_TEX2_BASE` and
`RAST_TEX2_SIZE` say what the second texture is and how the two make one colour (their product, twice
that, their sum, the sum less a half, or the one mixed with the other by an alpha). It works as trilinear filtering does: one more visit to the one
texture unit, after the first texture's one or two, so a clock more a pixel. The first texture's colour is kept, and
the second texture's visit combines the two and goes on. While two textures are on, each has half of the
texture cache, so that they cannot push each other out. The second one has mip levels of its own (TEX-36).
`two-textures.md` has all of it.

**Fog.** What is far away can fade into one colour, the sky's, say: each pixel's colour is
moved towards the fog's colour by an amount that goes by the pixel's depth
(`rtl/rast/rast_fog.sv`). The amounts are the PC's to choose: a table of 64, one for every
1024 depths, 0 for no fog to 255 for nothing but fog; between two entries the amount goes
evenly from one to the next, so the fog has no steps. Since it goes by the depth that every
pixel has anyway, fog costs no bytes per triangle, which is what is scarce. The depths are
what the PC makes them, and the demo takes them from 1/distance (so that they change evenly
across the screen): most of the table then covers what is near, and the demo's fog, from 7.5
units away to 20, has five entries to itself. That is enough for a smooth ramp, and no more.

**Alpha blending.** A translucent pixel does not replace what the framebuffer has at its place
but is mixed with it (`rtl/rast/rast_blend.sv`, `RAST_BLEND`): alpha of the pixel and the rest of
what is there, or, additive, alpha of the pixel added to what is there; or multiplied with it
(light maps, shadows); or, premultiplied, added to the rest of its alpha of what is there, for
textures whose colours were multiplied by their alpha beforehand (`alpha.md`). The order is the
program's: opaque things first, then the translucent ones from far to near with the depth write
off.

![A pixel's alpha](diagrams/alpha.svg)

(`alpha.md` is the reference for what follows: registers, arithmetic, use, cost.)

**A pixel's alpha, and the alpha test.** Every pixel has an alpha, 0 to 255, and two things look
at it: blending weights the pixel by it, and the alpha test draws the pixel or not by it. It has
three sources, multiplied (255 stands for 1): the constant alpha in `RAST_BLEND`, one value for
whatever is drawn while it stands; an alpha at each vertex, interpolated like the colours
(`RAST_MODE` bit 12, `vertex-alpha.md`); and the texture's alpha at the pixel. A texture has alpha if
its texel format says so (`RAST_TEX_SIZE` bits 10:9):

| Format | A texel's 16 bits | For |
| --- | --- | --- |
| RGB565 | 5 red, 6 green, 5 blue; alpha counts as 255 | opaque textures |
| ARGB1555 | 1 alpha, 5 red, 5 green, 5 blue | cut-outs: fences, leaves, sprites |
| ARGB4444 | 4 alpha, 4 red, 4 green, 4 blue | soft edges and translucent parts: smoke, glows, decals |

The alpha goes through the texture filter as a fourth colour part, so with bilinear filtering a
one-bit alpha still gives a smooth border: between an opaque texel and a transparent one it goes
from 255 to 0 by sixteenths. The vertices' alpha costs no word: it is the upper half of blue's.

The alpha test (`RAST_ALPHA_TEST`: a reference value and an alpha compare function, the same eight
as the depth's; "always" after reset) comes with the depth test, before anything is written. A
pixel that fails it writes no colour and no depth and is not read for blending, so a cut-out is
drawn like an opaque thing: in any order, with the depth buffer, at an opaque pixel's cost. In the
engine the texel's parts are widened by format, the alpha is filtered alongside the colour, while
the constant alpha is multiplied by the vertices'; then the two are multiplied and compared, and
the result waits for the depth test's (the stages are at the top of `rast_engine.sv`). The alpha itself goes on with the pixel, through the FIFO, to
`rast_blend.sv`, which makes the weight from it per pixel.

Until blending a pixel was one memory write. A blended pixel is a read and a write, and the SDRAM
does reads next to each other, or writes next to each other, at one a clock, and loses clocks
whenever it changes from the one to the other. So the unit works in runs: it asks for the read of
every pixel that arrives, up to 56 of them, while each waits in a FIFO for its answer; mixes them
as the answers come (six stages: widen the 16-bit word, multiply by alpha, add, dither, cut to 16
bits); collects the results in a second FIFO; and when no more pixels are at the door writes them
all. Then it reads again. The memory's answers carry no name and there are now two who read, this
unit and the texture cache, so `rasteriser.sv` never lets both have reads on the way. Two
triangles' pixels at one place are never read in one run: a triangle does not start before the
one before it is written. Without blending a pixel goes through the same six stages and nothing
is read. Between the engine's FIFO and the unit there is a pipeline register in both directions:
the FIFO's word comes late in the clock and would otherwise go on to the memory as a read's
address in the same clock. Dithering and the cut to 16 bits moved here from the engine, since they come after the
mixing.

Blended pixels are read from the memory and written back in batches of up to 56 (the unit's
FIFOs, `BLEND_FIFO`, hold 64), because the SDRAM loses clocks at every changeover between reads
and writes. Measured on the board with triangles that fill the screen: an opaque pixel takes 1.11
clocks (75 million a second), a blended one 2.59 (32 million a second), whether over or additive.
With triangles of 24 pixels a blended triangle costs about 50 clocks more than an opaque one: its
pixels have to be in the memory before the next triangle starts. (Batches of 504 were measured:
2.13 clocks a blended pixel, for 3.7 MHz of timing margin. Not taken.)

**Inside** (`rtl/rast/rast_engine.sv`). Per row, four clocks of preparation, in which the edges
step on. Then one pixel per clock goes to the **depth test**: ask the depth buffer (three clocks), compare
(nearer, unless `RAST_DEPTH` says otherwise). What does not pass ends there: a hidden pixel costs one clock, no
texel and no memory access. What passes goes into a FIFO of 16 pixels with its interpolants, and from that into a pipeline of 43 stages
(once more for each further mip level or texture that a pixel takes its colour from): divide for u and v and
choose the mip level (20 clocks), split them into texel numbers and fractions, work out where the
four texels are in the memory, ask the cache (three clocks), mix the four texels (bilinear
filtering), with trilinear filtering mix that with the other level's, with two textures combine
the two colours (two clocks), multiply by the pixel's colour (two clocks), move it towards
the fog's (two clocks); and if the pixel passes the alpha test, write the new
depth and put the pixel's memory address, colour and dithering number into a small FIFO, from which
they go on to `rast_blend.sv` (see "Alpha blending"), which blends if that is wanted, dithers,
cuts to 16 bits and writes as fast as the SDRAM takes the pixels. The stages cannot wait, so the engine counts the pixels
between the start of the pipeline and the exit of the FIFO, and starts no other while that count
equals the FIFO's size (64: more than the pipeline is long, or it would stop with the FIFO
empty). The walk goes on meanwhile until the FIFO behind the depth test is full: hidden pixels and the
preparation of rows cost nothing while pixels in front of them take two clocks or more. The depth is read early and written late, which
is allowed because no two pixels of one place are ever in the engine together. A pixel without a
texture goes the same way and asks the cache for nothing. What a pixel has from the start and needs
again after the division (depth, address, colour: 65 bits) does not go through the 22 stages'
registers but waits in a small memory, `rtl/common/delay_line.sv`: written in every clock, read at
the place written 21 clocks ago. Only the bit "there is a pixel" goes from stage to stage.

**The next triangle** is set up while this one is drawn. The engine takes a copy of what it needs
of the parameter list when it starts (the gradients, the edges' steps; the start values go straight
to where they are counted on), and from then on the list belongs to the next triangle. That one,
once set up, waits in the list until everything of this one is in the memory. And while it is set up or waits, primitive
assembly makes the words of the one after it, in the other half of the small memories that setup reads them from; it goes on
to edge setup when the list is free. So three triangles can be on their way. There are three kinds of write to
the rasteriser's registers (`rtl/rast/rast_write_kind.sv`): a vertex waits until the vertex buffer
is not being read, an index until primitive assembly is free, and everything else, the
state, until all before it is done. The state therefore never changes under a triangle, and nothing of it
has to be kept twice.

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
A fetch takes about 78 clocks, less than a microsecond.

As for the 2D accelerator, a Python model defines what is drawn (`sim/models/raster_model.py`),
the tests compare every memory write of the hardware with it (`sim/cocotb/test_rasteriser.py`),
and `python sw/host/raster.py check` does the same on the board with random triangles.

**Rules between modules.** A module's proof holds for users that keep to its rules: the proof
assumes them. Whether the design's own users keep them is another question, and the proof of
the module cannot answer it. So each such rule is one line, an instance of
`rtl/common/promise.sv` with a name that says what it is: an assumption in the proof, a check
in every simulation (the simulation stops in the clock the rule is broken and names the
instance), and nothing in the hardware.

```
promise never_over_full (.clk, .rst, .kept(!(in_valid && f_count == DEPTH)));
```

The queue has three (never more entries than it holds; `done` only for an entry that was
shown; not together with `back`), the cache two (no lookup while it is busy; `flush` only
while it is not), the edges' stepper four (no second step or load before a step has finished,
its numbers unchanged meanwhile, and the remainder below the denominator at each step), the
depth buffer two (no write while it is being cleared, none past its end), the 2D clipping one,
the SDRAM controller one ("same row as the request before" is true).
The stepper's last rule is the PC's to keep and not the hardware's; the one test that sends
numbers no triangle gives switches that check off for itself, and says so. Two things that
the engine says of itself are checked the same way, as plain assertions at the end of
`rtl/rast/rast_engine.sv`: the pixel FIFO, which cannot say no, is never given a pixel when
full; and no depth is read while a write to the same place is on its way, which is what "two
pixels of one address are never in the pipeline together" comes to. A third is in the memory
arbiter, about the SDRAM controller: an answer only when a read is waiting for one. (The
arbiter's proof does not assume that, so it is no promise: it holds for any controller.)

Speed: about 1.15 clocks per pixel, whatever the pixel has (shading, texture, filtering,
perspective, mip levels), so the FPGA could fill some 70 million pixels a second. What limits
the number of triangles over the serial line is that line and the PC (over the FT232H link: `ft232h-link.md`): a shaded, textured triangle in
perspective with mip levels is 129 bytes, which at 3 Mbaud allows about 2300 triangles a
second, or 38 per frame at 60 frames a second, and the Python that works one out takes about a
third of a millisecond. (At 1 Mbaud, where the line started, it was 12 per frame.) A texture
costs its fetches the first time it is drawn: 78 clocks for each block of 64 texels that is
needed, 80 microseconds for a whole 64×64 texture with its mip levels, and nothing after
that while it stays in the cache. The demo's three or four textures are fetched in its first
frames and never again.

How long a drawing takes is no longer something the PC can work out beforehand, so the PC
library no longer estimates it to keep the FPGA's input FIFO from running over. It goes by
bytes instead (`sw/host/hostlink.py`): the FIFO cannot hold more than has been sent since the
last reply, so before more than 4000 bytes would be out without one, the link asks for one.
A read that does not finish (Ctrl-C while the PC waits for the reply, or a reply that comes
short) leaves its reply on the line, where the next read would take it for its own; the link
notes that, and before its next command waits out a pause and throws away what has arrived.

Block RAM: 75 for the depth buffer, 68 for the texture cache (64 for the words, 4 for which
block is where) and 3 for the queue, of the chip's 208; the whole design uses 150.
