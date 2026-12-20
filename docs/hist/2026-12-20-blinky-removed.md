# The blinky taken out

*2026-12-20 · a clean-up, no new function · `rtl/host/sys_regs.sv`, `boards/ulx3s/top_ulx3s.sv`*

## The decision

The user's: "remove blinky part from design and all mentions". The blinky was the first
module of the project (2026-12-18): a counter with its top eight bits on the LEDs, small
enough to take through every tool once (lint, Verilator, cocotb, a proof, place and
route). It had stayed since as the "life sign" on the board and as the first thing
`make sim` ran.

One choice was mine and is the user's to turn back: with the counter gone, the LED
register's bit 8 ("the PC drives the LEDs") had nothing left to choose between, so it went
too. The register is now eight bits and the LEDs show it; they are dark after reset.

## What went

- `rtl/blinky.sv`, its proof `formal/blinky.sby`, its two testbenches
  (`sim/cocotb/test_blinky.py`, `sim/verilator/tb_blinky.cpp`), and its half of `make sim`,
  which now builds and runs the video simulator only.
- The counter and the choice between it and the register in the board's top; the core's
  `led_value` goes straight to the pins.
- `led_override` from `sys_regs`, the core, and the two test tops; `LED_OVERRIDE` from
  `hostlink.py`. `info` prints the eight bits; `check` still runs a light across the LEDs
  and then leaves them dark.
- The block in the system diagram and the name in the clocks diagram (both drawn again),
  the two mentions in `docs/plan.md`.

What stays: the worklog's line of 2026-12-18 that says it was added, and this entry. They
are the record.

## What the numbers said

- `make check FRESH=1`: 197 tests, 14 proof files, lint over 46 modules, all pass,
  8 min 17 s. (One test file and one proof file fewer than before.)
- Place and route over eight seeds: 8 of 8 meet 83.33 MHz, 88.63 to 96.76 MHz. Before, with
  the counter: 85.67 to 94.89. Those are the system clock's numbers and the counter was 28
  flip-flops on the pixel clock, so the difference is the luck of other placements, not a
  gain.
- Bitstream with seed 7: 96.76 MHz, 11,130 flip-flops, 16,139 LUTs, 13 multiplier blocks.

## What is not done

- **Not on the board.** The board still runs the bitstream of 05:03 (seed 7, 92.52 MHz),
  which has the counter. From reading the code, not run: the new `hostlink.py` works with
  it, since `check` reads back what it wrote either way, but without bit 8 the old
  bitstream does not show the running light and its LEDs keep counting. The next load of
  the board puts that right.
- The ID register still reads version 1. The register's format changed (bit 8 is not kept
  any more), and nothing reads the difference.

## Angles for a write-up

- The first module of a project is a tool for the tools. When it has done that, what it
  leaves behind is a mode bit in a register that only it needed.
