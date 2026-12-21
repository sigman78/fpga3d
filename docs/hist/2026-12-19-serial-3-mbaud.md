# The serial line at 3 Mbaud: one number changed, and what had to stay true around it

*2026-12-19 · Phase 6, part 5 · follows [mip levels](2026-12-19-mip-levels.md)*

The demo with two solids and the floor now puts every frame on the screen a sixtieth of a
second after the one before. At 1 Mbaud one frame in nine was late, in runs of up to 0.9
seconds, and that was what "slowing down time to time" looked like.

| 900 frames of the demo | 1 Mbaud | 3 Mbaud | 3 Mbaud, three solids |
| --- | --- | --- | --- |
| Frames a second | 53.4 | 59.5 | 59.5 |
| Frames that took one refresh | 795 | 899 of 899 | 899 of 899 |
| Frames that took two | 104 | 0 | 0 |
| Bytes a frame | 807 to 1581 | 807 to 1581 | 1853 to 2885 |
| Runs of late frames (longest) | 10 (26 frames) | none | none |

(The display itself makes 59.47 frames a second.)

## The decision

The user set the order when mip levels started: "go ahead with mip levels, and later we will
deal with the serial speed". The levels then made every triangle two bytes longer, the user
saw the result before I had named it ("visibly slowing down time to time - is that due serial
speed?"), and after the measurement that said yes: "go ahead with faster serial line next".

The plan's line for this step was "The USB chip does 3 Mbaud; shorter triangles would help as
much." I built the first half only. How, and with what around it, was mine to choose: the baud
rate by the parameter that was already there, a larger input FIFO instead of a new rule for
pacing, and tests at the board's real ratio of clock to baud.

## What changed in the FPGA: two numbers

`UART_BAUD` has been a parameter since the UART was written (`Makefile`, `top_ulx3s.sv`), and
both UART modules work out their clocks per bit from it:

    DIV = (CLK_HZ + BAUD / 2) / BAUD        rounded to the nearest whole number

At 1 Mbaud and 83.33 MHz that was 83 clocks, 0.4% off. At 3 Mbaud it is 27.8, so 28: the FPGA
sends and expects bits of 336 ns where the PC's are 333.3. It runs at 2.976 Mbaud, 0.8% slow.

The second number is the depth of the FIFO between the receiver and the bridge, 4096 bytes
from 1024, for the reason in the section after next.

## Is 0.8% off, with 28 clocks a bit, near enough?

A UART receiver finds each byte anew: it waits for the falling edge of the start bit, goes to
the middle of it, and takes a sample every bit from there. Its last sample, of the stop bit,
is 9.5 bits after the edge, so it can be wrong by half a bit over 9.5: about 5% either way.
Coarser counting eats into that: with 28 clocks a bit the edge is seen up to a clock late,
3.6% of a bit, where with 83 clocks it was 1.2%.

The tests of both modules ran at 25 MHz and 1 Mbaud only, a bit of exactly 25 clocks, the
case in which nothing is rounded. They now run twice, the second time with the board's
numbers (a 12 ns clock, 3 Mbaud), and a new test, `how_far_off`, sends 44 bytes back to back
at every rate from 8% slow to 8% fast in steps of half a per cent and logs which work:

| | Sender may be |
| --- | --- |
| 25 MHz, 1 Mbaud (25 clocks a bit, exact) | 5.0% slow to 5.0% fast |
| 83.33 MHz, 3 Mbaud (28 clocks for 27.8) | 6.0% slow to 4.0% fast |

The window is as wide as it was, and moved by the receiver's own 0.8% (in steps of 0.5%). USB
itself holds the chip at the other end to a quarter of a per cent. In the other
direction the transmitter's test decodes the FPGA's 336 ns bits with a receiver that expects
333.3 ns ones.

## The part that could have gone wrong: nothing can tell the PC to wait

The board has no flow control towards the PC: the pin file has RTS and DTR coming *from* the
USB chip and nothing going to it but data. A write to the 2D accelerator or the rasteriser
waits for the drawing before it, the bridge takes no bytes meanwhile, and the line goes on
delivering. What arrives waits in the FIFO; if that fills, a byte is dropped and `STATUS` says
so. The libraries avoid it by counting: each estimates, generously, the clocks of drawing it
has sent, and after 300,000 without a reply it stops and asks (`SYNC_CLOCKS` in `gfx.py` and
`raster.py`).

That number was chosen against how long the FIFO takes to fill, and the line is now three
times as fast:

| | Fills in |
| --- | --- |
| 1024 bytes at 1 Mbaud (before) | 853,000 clocks, 10.2 ms |
| 1024 bytes at 3 Mbaud | 287,000 clocks: less than the libraries count to |
| 2048 bytes at 3 Mbaud | 573,000 clocks |
| 4096 bytes at 3 Mbaud (built) | 1,147,000 clocks, 13.8 ms |

With the old FIFO the rule would have been wrong the day the baud rate changed, and nothing
in simulation would have said so: the tests do not model how fast a PC sends.

**What I started and dropped.** First 2048 bytes and a better rule, in the link itself: the
FIFO cannot hold more than has been sent since the last reply, so as long as that is under
its size no estimate of the drawing is needed at all, and a frame of the demo would never
have to stop and ask. I had the constants in `hostlink.py` when I read how the on-board
checks are built: they give the libraries a wrapper that sends every write to the board *and*
to the reference model, not the link. Pacing that lives in the link and is fed by the
libraries would have been bypassed, silently, by exactly the programs that send the most.
It can be done (the wrappers can pass it on), but it replaces a rule that has run on the
board through every step with one that has not, to save a round trip that the measurement
below shows the demo is not making anyway. So: 4096 bytes, which take longer to fill in
clocks than the old FIFO did, and the rule as it stands. It costs one block RAM (167 of 208).

## On the board

`hostlink.py test` and `memtest`, `gfx.py check`, `raster.py check` (16 rounds over two
seeds): all pass, `STATUS` 0 after all of it.

| | 1 Mbaud | 3 Mbaud |
| --- | --- | --- |
| Memory words a second, written / read | 50 k each way (the plan's figure) | 150.0 k / 147.3 k |
| Register writes a second, in a burst | | 42.2 k |
| Register reads a second, in batches | | 63.5 k |
| A write and a read, there and back | | 1.00 ms |

The round trip is the USB's, not the line's: 14 bytes are 47 microseconds at this rate.

The deliberate overflow in `hostlink.py test` needed more bytes to overflow a larger FIFO (a
read is 3 bytes in and 4 out, so one byte in four stays behind): 36,000 now. It is flagged,
and the link is back in step after it.

**The demo, frame by frame.** A script around the demo notes, for each frame, the bytes sent,
how many refreshes of the screen passed, and how long the PC took until everything was handed
to the serial port. The table at the top is its output. Three more things from it:

- **Where the edge was.** At 1 Mbaud a frame of 1452 bytes was on time and one of 1581 was
  not: all 104 late frames were of exactly 1581 bytes, one triangle (129 bytes) more than the
  largest that fitted. The line carries 1680 bytes in one refresh; the rest of the refresh
  went on the question "is it the next frame yet?" and on the PC.
- **The PC is faster than it looked.** "Working a frame out and sending it" took 5.6 ms on
  average at 1 Mbaud and 2.3 ms at 3 Mbaud, for the same frames: at 1 Mbaud the write to the
  serial port was waiting for the line. Three solids, 18.4 triangles a frame, take 6.0 ms
  (7.6 at most): about a third of a millisecond a triangle, in Python with exact fractions.
- **No frame stopped to ask.** The libraries' count never reached its limit inside a frame, in
  any of the runs: the rule that the larger FIFO keeps is, in the demo, not costing anything.

**What limits it now.** At 3 Mbaud a refresh is 5000 bytes, 38 of the longest triangles. At
a third of a millisecond each the PC works out about 50 in a refresh, less what it spends on
the rest. The two limits are close together, at about twice what the demo with three
solids draws. That is arithmetic from the measurements above, not a measurement: the demo has
no fourth solid to try it with.

## Timing

One more block RAM and a wider counter in a design that had lost its margin in the step
before:

| | Seeds 1 to 8, MHz (the build uses 5) | Meet 83.3 |
| --- | --- | --- |
| mip levels | 86.4 80.0 83.2 92.7 90.5 86.1 84.1 84.3 | 6 of 8 |
| This step | 92.2 88.6 81.0 84.5 89.3 86.0 86.8 88.1 | 7 of 8 |

Not an improvement to believe in: nothing here made anything faster. It says the placements
scatter by more than this change moved them, and that the bitstream on the board has 6 MHz
to spare.

## What the checks found

- **A test's patience, in the wrong unit.** The whole-system simulation ran at 1 Mbaud too.
  Moved to 3 Mbaud (33 clocks a bit at its 100 MHz, which makes the FPGA end 1% *fast*
  there), two of its nine tests failed in the part of the log I kept: "reply was 0 bytes". Not the design: the simulated PC
  gave up after a number of *bit times* (4000 was 4 ms, and became 1.3 ms), while what it was
  waiting for, the memory self-test, takes its time in clocks. The waits are in microseconds
  now. The run took 3 min 31 s before and 2 min 47 s after (with another test running beside
  it): much of it is waiting for serial bits.
- **Seven deliberate mistakes**, in the two UART modules and the slow mode below: all caught.
  Three of them only by the runs with the board's numbers: the receiver going to the wrong
  place in the start bit (4 clocks late), and the clocks per bit rounded down instead of to
  the nearest in the receiver and in the transmitter. At 25 clocks a bit, exact, there is
  nothing to round and four clocks of 25 are forgiven.
- **`make check`**: lint, 63 tests (59 before: the two UART tests a second time each, the
  slow mode, and the ends of `mip_base` from the step before), 39 proofs, all passing. No
  proof is new or changed: the two that concern this path, the bridge and the UART pair
  looped back, do not depend on the baud rate.

## Asked for along the way: a slow mode

The user, while this was in progress: "want to add for debugging purposes slow draw mode -
a) draw in visible front buffer / disable swapping b) add pause between triangle submissions
c) make it demo mode switch".

`python sw/host/raster.py demo --slow` (0.2 s, or `--slow 0.5`): the page on the screen is
the one drawn into, there is no second page, and after each triangle the library waits until
the FPGA has drawn it and then for the pause. Each frame starts with the cleared page and
stays for five pauses when complete. In this mode a frame is one sixtieth of a second on from
the one before, not wherever the clock has got to, or two frames would have nothing to do
with each other. In the library it is `Raster.slow(seconds)`, for any program. Tried on the
board: two frames of 8 triangles at 0.15 s in 4.2 s. What it shows that the fast demo cannot:
the order the triangles come in, each one's shape before the next covers part of it, and the
depth buffer at work when a later triangle goes behind an earlier one.

And after the step was committed: "make raster.py check mode switch do perform drawin on
screen instead off-screen". `raster.py check --screen` draws each round's random triangles
and rectangles on the page that is shown, 320 x 240, cleared to a dark grey first, and
compares it with the model all the same; `--slow` works here too. Off screen the surface has
a random size, a random place and random words to start with, which a check should have and
a picture should not, so that stays the default. On the board: three rounds on the screen,
one of them again with a pause, five off it, all ok.

## What is not built

- **Shorter triangles.** The plan's other half. A triangle is 129 bytes because every
  attribute is sent as start, gradient per pixel and gradient per row in 32 bits; most of the
  high halves are sign bits. Now that the PC's arithmetic is as close a limit as the line,
  shorter triangles alone would not double anything.
- **The rule that needs no estimates** (above): bytes sent since the last reply, against the
  FIFO's size.
- **A faster transport.** The user asked, mid-step, how fast the board's ESP32 could push
  triangles if the PC's part moved there. From the pin file: it reaches the FPGA by two
  serial pairs and by the six lines it shares with the SD card slot, which are its SPI pins.
  From the ESP32's documentation as I remember it, not measured here: 5 Mbaud on a serial
  pair, 40 to 80 MHz on SPI, four times that with four data lines, so 20 to 40 MB a second
  against the 0.3 of this step. At that point neither the line nor the rasteriser's 70
  million pixels a second is the limit, but the arithmetic for each triangle on a
  microcontroller. The bridge would not change: it takes bytes from any transport.

## Angles for a write-up

- "Change the baud rate" was a one-line change that was ready since the first step, and the
  work was finding what else had the old rate built into it without saying so: a FIFO's size,
  a constant in two libraries, a test's timeout.
- The measurement that explained "it stutters": all 104 late frames were the same size, one
  triangle over.
- Tests at a ratio where nothing rounds test less than they seem to: three mistakes that
  only 27.8 clocks a bit can see.
- The better rule not taken, and why the wrapper in the on-board checks decided it.
