# The FT232H link as a second way into the main design

2026-12-28. Steps 5 and 6 of `ft232h-link.md` (CMD-08, DEF-07). The link had run on the board with a test design of its own
(`2026-12-28-ft245-link-on-the-board.md`). Now the renderer has it: the same commands as over the serial line, some 45 times as fast,
chosen with `--link ft245` in every program. The serial line stays, for bring-up and as the fallback, and works at the same time.

## What it gives

Measured on the board (SRAM, seed 6), PC programs in Python on both sides of the comparison:

| | serial line | FT232H |
|---|---|---|
| block of words into the SDRAM | 0.3 MB/s at most (3 Mbaud) | 12.9 MB/s |
| the same back | 0.3 MB/s at most | 6.5 MB/s |
| triangles a second, depth only, as strips | 49,500 | 215,600 |
| triangles a second, shaded, as strips | 34,600 | 168,700 |
| the same with a texture | 22,400 | 146,000 |
| the same in perspective with mip levels | 19,500 | 119,900; as a list 145,900 |
| FPGA busy in these | 10 to 19 % | 62 to 81 % |
| one register read | 1.0 ms | 1.0 ms (2.0 with the latency timer at 2 ms) |

(`hostlink.py memtest`, `scripts/bench_grid.py`.) The demo was at 60 frames a second before and is now; it does not use the difference
yet. What limits the rate in the last rows was not looked for: the FPGA waits a fifth to a third of the time, and the PC's Python
and one command waiting for the next are both candidates.

## How it is built

- `rtl/host/host_ft245.sv`: the link and a `host_bridge`, unchanged. A command that has to wait holds the bridge, the FIFO fills,
  RD# stays high, the FT232H fills, and the PC's write waits. No byte is ever dropped for want of room.
- `rtl/host/host_arbiter.sv`: two bridges, one register bus. The bus changes hands between two accesses only, and a port that waits is
  passed at most once. It stays with the last owner, so a port that works alone loses no clock.
- **Not solved, on purpose:** a block command is many accesses, and the other port's may come in between. Two programs that both use the memory address
  register or the rasteriser disturb each other. One draws, the other looks.
- `sys_regs`: `LINKS` (0x0018) says the link is there; `FT_TAKEN` and `FT_GIVEN` (0x001C, 0x0020) count its bytes. Not in `STATUS`, which programs
  compare with 0. The count is the only thing that shows a byte lost or doubled on the wires, which is what this link did at first.
- `FT_LINK=0` builds without it (89.61 MHz with seed 1). The link costs 633 logic cells, 427 flip-flops and 2 block RAMs: 2 % of what the design has.
- With the breakout attached and no program using it, which is the usual state, not one byte is read or given (1,500 frames of the demo over the serial line). Without the
  breakout RXF# is pulled up in the FPGA, so nothing should be read either, whatever the open clock pin does: **not tried**.

## The PC's side

`sw/host/ft232h.py` has the chip and a port that behaves as `serial.Serial` does; `hostlink.py` needs to know little more than which one it has.
Five things that were not in the plan:

- **Short writes are gathered.** Each write to the USB costs a transfer, and the drawing library sends a command at a time. (The kernel does this for a
  serial port.) They go out when something is read, at 16 kB, or with `HostLink.flush()`, which is needed before a pause.
- **Closing stops the FT232H's clock**, and what is still inside is lost: `hostlink.py write` would have done nothing. So the link reads a register before it closes,
  whose reply comes after everything else has been taken.
- **A hang** (it has not happened since the FPGA reads one clock in four): the chip is reset and the program is told, with `LinkWasReset`. Commands
  sent since the last reply may be lost, and nobody knows how many, so nothing is sent again in silence. The exception is a memory
  block with nothing unanswered before it: it states its own address and is simply done again.
- **After a killed program the first bytes are lost.** If a program is killed while it sends, whatever the next one sends in its first milliseconds never
  reaches the FPGA, in more than half of the cases; what comes later does. It is not the USB's packet numbers (clearing them changed nothing, 28 of 48 against 30 of 48, and two packets
  in a row are lost together), and purging or switching the mode again does not help. Why is not known. So the link sends one zero byte first, which the
  bridge ignores, and waits 10 ms: 28 of 28 opened after that.
- **A full FT232H is not a hang.** If nothing is taken for 5 seconds but the chip answers, that is an error without a reset.

The limit of 4,000 unanswered bytes is for the serial line only (DEF-07). The batches of reads stay: replies have to be fetched, or the way back fills up.

## Timing

16 placements: 14 meet 83.33 MHz, 80.7 to 93.6 MHz, middle 89.1. Before the link it was 15 of 16. The two that fail do so in the
blend unit and in attribute setup, not in the link; but the new bridge's byte counter is among the 20 slowest registers in 11 of 16 (90 MHz at worst).
The FT232H's clock makes 72 to 82 MHz of the 60 it needs. The pins are right in every placement that meets the clock. The default seed is 6 now (93.55 MHz): 7 is one of the
two that fail. `make seeds` counts a placement as failed also if another clock than the system's is too slow; it looked at that one only.

## Checks

- The arbiter is proved for all time (`formal/host_arbiter.sby`).
- The bench of the whole system runs all its tests over both links, the FT232H's against the chip's model, and four more with both at once: byte counts, both
  asking all the time, a drawing that makes the PC wait while the serial line waits too, and replies nobody fetches.
- Four deliberate faults: an answer to both ports, the bus taken in the middle of an access, a port never let in, bytes taken while the bridge is busy.
  The proof stops the three in the arbiter, the bench all four.
- The PC's library against a chip that hangs at every awkward place, 15 tests.
- On the board: `hostlink.py test` and `memtest`, `raster.py check`, `gfx.py check` and the demo over the FT232H; the serial line's own test; 604 MB through the SDRAM in a
  minute with the worst patterns, no word wrong, 302,051,523 bytes counted of as many sent, while the serial line made 29,430 reads, all right; a hang made up in the PC's
  library with a real USB reset, twice.

- The test design again with the final settings (the latency timer is 1 ms now, it was 2): all runs right, 14.88 MB/s to the FPGA.

## Known defect

Ctrl-C in the middle of an upload left about 540 bytes in the chip twice, in the first 28 tries; they reached the FPGA when the link was opened next, where they
are read as commands. In 248 further tries it did not happen again, with or without more purging, so there was nothing to try a remedy on. DEF-13 in `gpu-spec.md`.

## For a write-up

- The gateware worked on the first load. What it took to get there was in the test design before: the wires, not the logic.
- "Behaves like a serial port" hides three things a serial port does for you: gathering, draining on close, waiting for what you asked for.
- A bench can be slow for silly reasons: a model that woke up every nanosecond to see whether it was wanted made a test run ten times as long.
- The review before the end asked what a killed program leaves behind. That found the only fault of the day that a user would have met.
