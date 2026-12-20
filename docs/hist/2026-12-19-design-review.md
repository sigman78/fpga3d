# Six readers and no builds: a review of the whole design, and what it found

*2026-12-19 · after Phase 6, part 10 · follows [textures that are not square](2026-12-19-non-square-textures.md)*

Ten features went into the rasteriser in a day, each with its tests, its proofs and its run on
the board. Then the user asked for the whole design to be read again by somebody who had not
built it. The readers found no fault in the main paths. They found one place where the
hardware and the model differ, which I had put in that same evening; one fault that the
hardware and the model share, so that no comparison of the two could ever show it; two faults
in the PC's library; and two places where what runs on the board is not what was proven or
simulated. All six are fixed. The rest of what they found is a list for later
(`docs/review-2026-12-19.md`).

## The decisions

The user's: *"Now i want to push changes, then run subagents to review whole design for
soundness, simplifications, missing optimizations"*.

How to run it was mine. Six reviewers, one area each (pixel pipeline; cache and memories;
SDRAM, video, host link and the 2D accelerator; PC library and protocol; verification;
architecture, timing and resources), each asked for at most twelve findings that can be
checked: where, what, how sure, what it would take to confirm. They were to read only: no
builds, no tests in the repository, nothing on the board. Scripts of their own outside the
repository were allowed, and several wrote them.

And one rule for myself, said to the user before any report came in: I check a reviewer's
claim that something is wrong before I pass it on. A report arrives in the same sure voice
whether it is right or not.

I gave the user the list in three parts: wrong today (four items), not checked where it runs
(three), and proposals for timing, size and speed, marked as the reviewers' derivations. The
user's answer: *"Lets open fix branch and do 1-6 now."* Item 7 (the proofs' assumptions
asserted in simulation) and everything after it are not built.

## What I checked before believing it

- **The surface order.** The reviewer predicted the fault from reading and had run only the
  model (6 pixels, 4 written). I ran the same case on the hardware in a throw-away copy of the
  repository: 6 written. A real difference between hardware and model.
- **The dithering.** On the model: a flat 0x8410 with dithering comes out as 0x8410 in 8 of
  the pattern's 16 places and 0x8C31 in the other 8; red 28 as 28 in 2 places and 29 in 14.
- **The interrupted read.** The reviewer had reproduced it with a stand-in for the serial
  port. I read the code path: nothing in `hostlink.py` notes a read that does not return.
- **The two gaps in what is checked.** By reading the proof's script, the test's parameters and
  the board's top level: the three sets of numbers are different.

## The six fixes

### 1. A surface in a texture's order, three pixels wide

With mode bit 8 a surface is laid out like a texture: the bits of x and y take turns for as
many bits as the shorter side has, and the rest of the longer side follows above. "As many bits
as the shorter side has" was the side's logarithm rounded down. For a side of 8 that is 3 bits
and right. For a side of 3 it is 1 bit, and x = 2 does not fit into one bit: its upper bit
went above, where it landed on the same address as x = 0 of the same row.

Two pixels at one address is wrong in itself, but it was also a fault in time. The pipeline
reads a pixel's depth at stage 35 and writes the new one at stage 39. It relies on a rule that
is written at the top of `rast_engine.sv`: two pixels of the same address are never in the
pipeline together. Here they are two clocks apart. The second read the depth before the first
had written it, passed the test against "far", and was drawn. The model takes pixels one at a
time and drew one.

The library refuses such surfaces, so only somebody writing the registers by hand could get
there. It came in with the non-square textures, when surfaces of two different powers of two
were allowed and the logarithm of the shorter side became a register.

The fix is to round up: one line in `rast_regs.sv` and one in the model. Rounded up, the
shorter side's coordinate always fits into the bits that take turns. A surface whose sides are
not powers of two is then the corner of the next one up whose sides are: every pixel has an
address of its own, with holes between them.

```
before:  for (int i = 1; i <= 10; i++) if (number[i]) n = 4'(i);               // highest set bit
after:   for (int i = 0; i <= 9; i++) if (number > 11'(1 << i)) n = 4'(i + 1); // bits of number - 1
```

### 2. Dithering one colour into two

The memory has 5 bits of red. The pipeline works with 8, and widens 5 to 8 by repeating the
upper bits below, so that 0 stays 0 and 31 becomes 255: red 16 becomes 132, which is 8 × 16
and 4 more. On the way back, dithering added the pattern's number (0 to 7) and cut 3 bits off,
as if red 16 were 128. The 4 more were carried up in half the pixels: 16 and 17, half each.

So a triangle of one colour, drawn with dithering, was speckled, and so was a texel that is
not filtered. I had seen the speckle earlier, taken it for what dithering does to a flat
colour, written that into the library's documentation ("one flat colour that is dithered looks
speckled") and left dithering off for flat triangles in the demo. The model was written from the same wrong idea as the
hardware. Every test compared the two and they agreed.

The fix is to dither on the memory's scale. On it the 31 colours are 8 apart and the largest
is 248, not 255: take a 32nd of the part off first (for green, with 63 colours 4 apart, a
64th). One of the memory's own colours is 8 × its number plus its upper 3 bits; a 32nd of it
is exactly those 3 bits; what is left is 8 × its number, with nothing below for the pattern
to carry up. And 255 becomes 248, so 248 + 7 cannot go past the top and the clamp is gone.

```
before:  min(255, part + little)
after:   part - (part >> 5) + little        // green: part >> 6
```

In the hardware that is three 8-bit subtractions in stage 37, where the addition already was.
The model's test now takes all 65,536 colours at all 16 places of the pattern and asks for the
same colour back.

### 3. Ctrl-C in the middle of a read

The demo is stopped with Ctrl-C, and spends most of its time waiting for a reply: the frame
counter, read until it changes. The interrupt arrives in the middle of that read. The request
has gone out and the reply comes back to nobody. The demo then reads its counters for the
closing statistics, and each read gets the reply to the one before it.

The link now notes when a read or a write did not finish (`_midway`, set before each and
cleared after), and gets in step again before its next command: it waits until the line has
been quiet for longer than the bridge's timeout and throws away what arrived. The same covers
a reply that came short.

### 4. Half a triangle left in the FPGA

The FPGA collects a triangle's parameter words in a list and starts when the list is full. A
program that is stopped in the middle of a triangle leaves half a list, and the next program's
first words are taken as the other half. Any write to the control register starts the list
afresh; the demo and the check each happened to make one before their first triangle, which is
why it had not been seen. Now `Raster.__init__` makes one.

### 5. The SDRAM controller at the board's numbers

The controller's proofs are about clocks: so many between opening a row and reading it, so
many before the row may be closed. The numbers of clocks are worked out from the datasheet's
nanoseconds and the clock's speed. So a proof is a proof for one speed. There were three sets:
100 MHz with CAS latency 3, 25 MHz with CAS latency 2, and 25 MHz with the pin registers. The
board has run at 83.33 MHz since the clock was lowered from 100 MHz for timing, with CAS
latency 2 and read data 6 clocks late. Its numbers:

| | row cycle | row open | open to access | close | read to write |
| --- | --- | --- | --- | --- | --- |
| board: 83.33 MHz, CL 2, delay 6 | 6 | 5 | 2 | 2 | 8 |
| fast: 100 MHz, CL 3, delay 6 | 7 | 5 | 3 | 3 | 8 |
| slow: 25 MHz, CL 2 | 2 | 2 | 1 | 1 | 4 |

No row of the table that was proven is the board's. The fix is three lines in
`formal/sdram_ctrl.sby` (prove, bounded check, covers) with the board's parameters, and a
third run of the simulation with the board's pin registers between the controller and the
chip's model (`PADS` in `tb_sdram.sv`), which checks the same rules in nanoseconds. All pass.
The board's own memory test had passed all along; a rule broken by a nanosecond or two need
not show there.

### 6. The rasteriser at the board's sizes

The rasteriser is simulated in two builds: textures up to 128 a side with 64 cache blocks, and
up to 32 with 4. Small builds simulate fast and reach the cache's hard cases often. The board
has 256 and 1024. With 1024 blocks each of the cache's four memories is 16 block RAMs and a
word's place chooses one of them; in the small builds each memory is a single block RAM, so
that choice was in no simulation. And nothing with a side of 256 had ever been drawn by the
hardware: the board's own check stopped at 64.

Now a third build in simulation has the board's sizes and runs seven of the tests, and
`raster.py check` on the board draws textures up to 256 × 256, which is more blocks than the
cache keeps.

## What went wrong on the way

- **I cut a module's port list off.** A scripted edit of `tb_sdram.sv`'s parameter list took
  the ports with it. The simulator said so at once.
- **The new build failed one test twice, and neither was the hardware.** `texture_levels` asks
  for a texture one size above the build's largest, to see it refused by the build; at 256
  that is 512, which the library refuses first. Then its guard "more than half of the
  texture's blocks were fetched" fell short: 365 of 1,366, because 64 × 64 pixels show a 16th
  of a 256 × 256 texture. Both are the test's own numbers, written for smaller builds.
- **One deliberate fault survived.** Of thirteen faults put into the six fixes, twelve failed a
  test. The thirteenth took out the write of fix 4 and everything passed: I had fixed it
  without a test. The test is in now, and the fault is caught.
- **Interrupting the demo from a script took three tries.** `timeout -s INT` and a detached
  process each gave me no output to read; a Python parent that starts the demo with the
  default interrupt handler and sends the signal after a few seconds worked.

## Checks

- `make check`: 88 tests (82 before: two for the link, two for the model and library, one
  more run of the SDRAM controller's, one more build of the rasteriser) and 45 proofs (42
  before: the three for the board's SDRAM numbers).
- Thirteen deliberate faults in the fixes, six in the hardware, four in the model, two in the
  link, one in the library: all caught, after the one added test.
- Timing, with nothing done for timing: all 8 seeds meet 83.33 MHz.

  | | seeds that meet 83.33 MHz | range | the build's seed (7) |
  | --- | --- | --- | --- |
  | Before | 6 of 8 | 82.2 to 94.5 | 93.93 |
  | After | 8 of 8 | 86.3 to 91.9 | 86.80 |

  The netlist grew by 61 LUTs (14,717; flip-flops 12,405 as before) and every seed's placement
  is another one. The two paths that failed before are still in the design; this is luck, not
  a repair.
- On the board, with the new bitstream: link test, memory test, 2D check; `raster.py check`
  with 8 rounds on seeds 1, 2 and 3 and on screen, textures up to 256 × 256 among them, all the
  same as the model. The demo stopped by an interrupt four times at different moments: the
  closing statistics right each time (12 triangles, 66,400 to 66,500 pixels a frame, busy
  1.75 ms).
- The session that did this work stopped before it was written up. This entry and the commit
  were made from its record; `make check` was run again first, and the board was not.

## What is not built

Everything else in `docs/review-2026-12-19.md`. The parts that matter most:

- **Timing cuts** for the two paths that fail on some seeds (the SDRAM controller's decision,
  the cache's miss), derived by two reviewers who agree with each other, not built. They are
  the start of the simplification round, and what the parked alpha blend waits for.
- **The proofs' assumptions as assertions in simulation** (item 7 of the list).
- **The serial line.** A byte takes as long as 250 pixels. Set-up with whole numbers in
  Python (7.5 times faster, measured by the reviewer on a prototype that is not in the
  repository) and the edges worked out in the FPGA (129 to 105 bytes) are the two that count.
- **The 2D accelerator stays**, on the reviewer's advice: 6.5% of the logic and on no slow
  path.

## Angles for a write-up

- Model and hardware agreeing is not the same as either being right: the dithering fault that
  two implementations shared, and a note in the documentation that explained it away.
- A rule in a comment ("two pixels of one address are never in the pipeline together") that
  another change, three files away, quietly broke.
- Proven, but for which numbers? A proof in clocks is a proof for one clock.
- Small builds find more faults per second, and never the board's.
- Reviewers who may only read, and a builder who checks what they say before repeating it.
- The fault put in on purpose that nothing caught, and what it said about a fix without a test.
