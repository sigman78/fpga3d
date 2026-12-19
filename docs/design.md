# Design overview

How the gateware is put together today. The diagrams are Mermaid sources in `diagrams/*.mmd`,
rendered to SVG with `make diagrams` (the renderer is optional: `scripts/bootstrap_diagrams.sh`).
Update them in the same commit as a change to the structure they show.

Colours mean the same in every diagram: blue is the 100 MHz system clock, green the 25 MHz pixel
clock, amber the 125 MHz serialiser clock, grey is board-specific code, white is outside the FPGA.

## Blocks and clocks

![System overview](diagrams/system.svg)

`boards/ulx3s/top_ulx3s.sv` holds only what is specific to the board: the PLL, the pins and, for
now, the test-pattern video path. Everything on the system clock is `rtl/vgafpga_core.sv`, which
knows nothing about the board and is simulated whole in `sim/cocotb/test_core.py`.

The video path and the system side do not exchange data yet. The only signal between them is
vsync, for the frame counter. That changes with the framebuffer: scan-out will read the SDRAM.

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
| TMDS symbols, pixel clock to serialiser clock | both clocks come from the same PLL at a ratio of 5; the serialiser loads in the middle of the pixel (`rtl/video/tmds_serializer.sv`) |
| buttons and the serial input | two-flop synchronisers (`sync_ff`, and inside `uart_rx`) |

## From a serial byte to the SDRAM

![Memory path](diagrams/memory.svg)

Thick arrows are valid/ready streams: a word moves in a clock in which the sender says valid and
the receiver says ready. The register bus is one access at a time, and a target may make the
bridge wait; that is how a memory access from the PC takes as long as the SDRAM needs.

The two `pipe_reg` stages add nothing to what the design does. They are there so that the logic
between two flip-flops fits in a 10 ns clock: the first after the FIFO's block RAM, whose output
arrives late, and the second between the memory users and the controller.

Register addresses are listed at the top of `rtl/host/sys_regs.sv`, `rtl/mem/mem_regs.sv` and
`rtl/mem/mem_bist.sv`, and the wire format of the host link in `rtl/host/host_bridge.sv`.
