# Backing off: the system clock goes from 100 to 83 MHz

*2026-12-19 · Phase 4, step 2 · follows [the 2D accelerator entry](2026-12-19-2d-accelerator.md)*

The 2D accelerator left the design meeting 100 MHz on four of eight place-and-route seeds. The
remaining slow path was in the SDRAM controller, a module with a proof that would have to be
redone. The decision was not to do that, but to lower the clock, and raise it again when
something needs the speed.

## Why lower the goal instead of fixing the path

The argument, as it was made during the work: 100 MHz was never a requirement. It was a round
number chosen when the SDRAM came up. If a simple 2D engine is a tight fit at that frequency,
every later block will be a fight too, and each fight costs a session that teaches the same
lesson again. Relax now, tighten later, with a reason.

What the frequency actually buys is memory bandwidth: one SDRAM word per clock. Going from 100
to 83.3 MHz is 17% less of that. The display needs 320 words per line pair, the demo redraws
everything at 60 frames a second with time to spare, and nothing else is waiting.

What stays from the timing work: the register stage on the register bus, the three-clock
clipping, the register after the line buffer. Those are improvements at any frequency.

## Why 83.3 and not 80 or 90

The PLL's internal oscillator runs at 500 MHz, because that is the one frequency that gives the
video clocks exactly (125 MHz = 500/4, 25 MHz = 500/20). Every other clock is 500 divided by a
whole number, so the choices near 100 are 100 (÷5), 83.3 (÷6), 71.4 (÷7), 62.5 (÷8). The next
step down is 83.3 MHz, a 12 ns period.

It is now one parameter, `SYS_DIV`, in the Makefile.

One change inside the PLL was needed to make that possible. The PLL locks its oscillator by
comparing a divided output with the 25 MHz input, and it had been using the system clock for
that (100 MHz ÷ 4). 83.3 MHz is not a whole multiple of 25. The feedback now goes through the
125 MHz video clock (÷ 5), which never changes, and the system clock is free to be anything.

## The part that cannot be computed: the SDRAM clock phase

The SDRAM gets its own copy of the clock, delayed, so that it samples our commands when they are
stable and so that its read data arrives when *we* sample. The right delay depends on the board:
pin delays, trace lengths, the chip. It was measured for 100 MHz and had to be measured again.

`scripts/sdram_scan.py` builds one bitstream per setting, loads each onto the board, and runs
the in-FPGA self-test over all 32 MB. 24 bitstreams this time (12 phases in 1 ns steps × two
read delays), built 16 at a time. Words read back wrong:

```
delay     0°    30°    60°    90°   120°   150°   180°   210°   240°   270°   300°   330°
    5   100%     ok     ok     ok     ok     9%   100%   100%   100%   100%   100%   100%
    6    25%   100%   100%   100%   100%   100%     ok     ok     ok     ok     ok     ok
```

With a read delay of 6 clocks the memory is error-free from 180° to 330° (6 to 11 ns of delay).
The default is the middle, 255°, with at least 2.5 ns to spare on either side.

The two edges of that window have different causes, and a rough timing model gets both about
right:

- **Below 180°: the read data is not there yet.** The chip answers 5.4 ns after its own clock
  edge, and then the data has two I/O buffers to cross. The model puts the limit near 5.3 ns of
  delay; the board fails at 5 ns (150°) and passes at 6.
- **At 0°/360°: the chip's clock edge meets our pins changing.** That is a setup-and-hold
  violation on the command pins, and it breaks everything, not just reads.

Compare with the 100 MHz measurement (read delay 6: 126° to 342°, middle 234°): the window is
about as wide in nanoseconds, but it sits elsewhere. The phase is not a constant of the board;
it is a constant of the board *at one frequency*.

A note from the earlier scans that is worth repeating wherever this is written up: the test
pattern matters. Measured with isolated single reads, the window looked almost twice as wide,
because after a lone read nothing drives the data pins and the old value lingers. Only reads in
consecutive clocks show the real window.

## Result

| | 100 MHz | 83.3 MHz |
| --- | --- | --- |
| Seeds meeting timing (of 8) | 4 | 8 |
| Reported maximum, MHz | 95.5 to 106.0 | 93.1 to 103.6 |
| Margin of the worst seed | −4.5% | +12% |
| Self-test, 32 MB | 0.36 s (93.7 M words/s) | 0.42 s (79.7 M words/s) |
| Demo (background + 12 sprites per frame) | 59.5 frames/s | 59.5 frames/s |

On the board at 83.3 MHz: host-link test, eight self-test passes, memory test, drawing check
against the model (six rounds) and the demo all pass; no late display lines, no dropped bytes.
The serial link runs at 83 clocks per bit instead of 100, 0.4% off 1 Mbaud, which is nothing.

The reported maximum frequency barely moved (the same logic, the same placer), which is the
point: nothing was made faster, the requirement was moved to where the design already was.

## What it costs to go back

`make bit SYS_DIV=5 SDRAM_PHASE_DEG=234` builds the 100 MHz design as it was (checked: it
builds and reports 106 MHz with the default seed; it has not been loaded onto the board since
the PLL's feedback changed). To make 100 MHz comfortable again, the SDRAM controller's row comparison should move
one stage earlier (described under "An idea not built" in the previous entry). The phase
default for 100 MHz is recorded in `boards/ulx3s/sdram_pads.sv`.

## Angles for a write-up

- *"Why 100 MHz?" is a question worth asking before the third timing fix, not after.*
- *A PLL gives you a menu, not a dial: why the next step down from 100 is 83.3.*
- *Measuring an SDRAM clock phase with 24 bitstreams, and what the two edges of the window mean.*
