# Design overview

How the gateware is put together today. The diagrams are Mermaid sources in `diagrams/*.mmd`,
rendered to SVG with `make diagrams` (the renderer is optional: `scripts/bootstrap_diagrams.sh`).
Update them in the same commit as a change to the structure they show.

Colours mean the same in every diagram: blue is the 100 MHz system clock, green the 25 MHz pixel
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
clocks of the 6400 there are in two display lines, so a line is never late unless the memory is
kept from the display; if one ever is, `FB_STATUS` says so.

## Clocks, resets and crossings

![Clocks and resets](diagrams/clocks.svg)

One PLL makes every clock from the board's 25 MHz oscillator. `clk_sdram` goes to the SDRAM's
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

Three users share the controller through `rtl/mem/mem_arbiter.sv`. When more than one asks, the
lowest port wins: the display, which has a deadline, then the self-test, then the PC. The
arbiter remembers which port each read came from, so every answer goes back to whoever asked.
While a self-test runs, the PC's accesses wait, so that nothing changes the memory between the
test's two passes.

The controller (`rtl/mem/sdram_ctrl.sv`) takes one request per word and leaves the row it used
open. A request for the same row (512 words) goes straight onto the pins, so a run of nearby
addresses moves a word per clock, reads and writes mixed; a request for another row costs
8 clocks while one row is closed and the other opened. The arbiter suits this: a user that
keeps asking keeps the controller until a lower port asks. The in-FPGA self-test now passes
over all 32 MB in 0.36 s, 94 million words a second.

The three `pipe_reg` stages add nothing to what the design does. They are there so that the
logic between two flip-flops fits in a 10 ns clock: the first after the FIFO's block RAM, whose
output arrives late; the second after the PC's memory requests, which come out of the bus
address decode late; the third in front of the controller, whose "ready" depends on which row
the request is for. Each has two words of storage, so it still passes a word per clock although
neither side sees the other's signals within a clock.

Register addresses are listed at the top of `rtl/host/sys_regs.sv`, `rtl/mem/mem_regs.sv`,
`rtl/mem/mem_bist.sv` and `rtl/video/fb_regs.sv`, and the wire format of the host link in
`rtl/host/host_bridge.sv`.
