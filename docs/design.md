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

The picture is either the built-in test pattern or the framebuffer: 320x240 pixels of 16 bits
(RGB565) in the SDRAM, each shown as 2x2 pixels on the 640x480 display. The display side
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

Four users share the controller through `rtl/mem/mem_arbiter.sv`. When more than one asks, the
lowest port wins: the display, which has a deadline, then the self-test, then the PC, then the
2D accelerator. The arbiter remembers which port each read came from, so every answer goes back
to whoever asked. While a self-test runs, the PC's accesses wait, so that nothing changes the
memory between the test's two passes; they also wait while the accelerator draws, so the PC
reads back what a command drew without asking whether it has finished.

The controller (`rtl/mem/sdram_ctrl.sv`) takes one request per word and leaves the row it used
open. A request for the same row (512 words) goes straight onto the pins, so a run of nearby
addresses moves a word per clock, reads and writes mixed; a request for another row costs
several clocks while one row is closed and the other opened. The arbiter suits this: a user that
keeps asking keeps the controller until a lower port asks. The in-FPGA self-test now passes
over all 32 MB in 0.42 s, 80 million words a second.

The three `pipe_reg` stages add nothing to what the design does. They are there so that the
logic between two flip-flops fits in a 10 ns clock (the design's own target; the board now
gives it 12): the first after the FIFO's block RAM, whose
output arrives late; the second after the PC's memory requests, which come out of the bus
address decode late; the third in front of the controller, whose "ready" depends on which row
the request is for. Each has two words of storage, so it still passes a word per clock although
neither side sees the other's signals within a clock.

The register bus has a register stage of its own in `rtl/vgafpga_core.sv`: a target takes an
access in one clock, and the bridge gets the answer from flip-flops in the next, so the address
decode and the choice among every register's read value do not have to fit in one clock.

Register addresses are listed at the top of `rtl/host/sys_regs.sv`, `rtl/mem/mem_regs.sv`,
`rtl/mem/mem_bist.sv`, `rtl/video/fb_regs.sv` and `rtl/blit/blit_regs.sv`, and the wire format
of the host link in `rtl/host/host_bridge.sv`.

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
