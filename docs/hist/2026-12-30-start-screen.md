# A start screen

*2026-12-30. Asked for by the user, for this project and for [pvrfpga](https://github.com/sigman78/pvrfpga): "instead of test pattern draw bitmapped font project name with subtle gradient effect, underline with spectrum-era-like sectioned gradient bar, dotted 1 px screen borders. Preferably this should be initial framebuffer contents". TGT-21 in `../gpu-spec.md`.*

![The start screen](../start-screen.png)

## In the framebuffer, not beside it

The framebuffer is in the SDRAM, and a bitstream cannot put anything there. So it is written: `rtl/video/start_screen.sv` begins with the reset, waits like everybody until the SDRAM has started, writes 76,800 words from address 0 on, one a clock, and turns the framebuffer on. That takes about a millisecond, where a monitor takes a second to find the new signal.

The picture is worked out and not stored; as words it would be 75 block RAMs, and 33 are free. What is stored is five letters of 64 bits.

What that brings over a picture made on the pixel clock, as the test pattern is:

- It is an ordinary framebuffer. The first thing that is drawn goes over it, and nothing has to be turned off.
- It says something: the SDRAM works, its timing at the pins is right, and the display reads it. If the SDRAM does not start, the test pattern stays.

What it costs is that its pixels are the framebuffer's, 2x2 on the monitor. So the dotted line of one pixel is two wide on the glass.

**The test pattern stays,** as what is shown with the framebuffer off (`hostlink.py fb off`). It needs no memory, which is what one wants of it when the memory is in doubt.

## What is on it

`sim/models/start_screen.py` says it pixel for pixel, and draws the file above.

- The letters have 8 by 8 cells, as the home computers' had, each cell 4 by 4 pixels. From white at the top to a light blue, a step every second row: red and green are 31 and 63 less half the row, which in hardware is the row's bits turned over.
- The bar has seven sections, one under each letter, in the seven colours that a ZX Spectrum has beside black. Each goes from dark to bright in four steps, and all are slanted as the stripes on that machine's case.
- The dots begin in all four corners, so the first and last row and column can be seen to be on the screen. That is what the test pattern's white frame was for.

## Out of a program's way

A program can begin while the picture is being written. Nothing it does may be painted over.

- **The PC's own accesses to the memory wait,** as they do for a drawing.
- **What it has drawn comes later by itself.** The picture goes through the PC's port of the arbiter, which comes before the blitter's and the rasteriser's, and has a word there in every clock from the first to the last. So none of theirs can get in between. An assertion watches that there is no gap.
- **What it has said about the display counts.** `FB_CTRL` becomes 1 when the picture is there, but not if it has been written before.
- **A self-test of the memory** stops the picture, which goes on afterwards: while one runs, the arbiter does not see the PC's port. The rows that were there before it have the self-test's numbers in them then, and the framebuffer is turned on all the same. That takes a self-test in the first millisecond.

Two things are different for who uses the board:

- **The framebuffer is on after every load.** So a self-test (`hostlink.py bist`, `memtest`) can be seen on the monitor, as coloured noise. Before, the test pattern was over it.
- **A reset writes to the memory.** The first 76,800 words used to survive the button FIRE1 and do not any more.

## How it is tested

- The unit alone: all 76,800 words are the model's, with a memory that takes every word and with one that takes some; a reset in the middle; no gap.
- The whole system, on both links: the monitor's picture is the model's, with nothing sent but questions; a rectangle, two words and `FB_CTRL` sent while it is written; the self-test of the same words started then. The other tests of the whole system run without it, since they begin with the memory free.
- Nine deliberate faults: all found (the PC's port open during a self-test, the PC not made to wait, the picture read and not written, the display setting overruled, a gap, the last word early, the bar a pixel off, the dots not mirrored, the shades upside down).

## Size, timing, board

91 LUTs and 132 flip-flops, no block RAM and no multiplier. (At first it had one: yosys takes a multiplier block for "times 6" of a number of two bits. Two additions do it.)

**It made a path slower that was none of its own.** The picture goes into the register in front of the PC's port of the arbiter, so "there is a word" became a condition with one more part. That signal comes late anyway, from the register bus through the address decoder, and it had to reach the enable of all 41 bits of data. What the path allows, in MHz:

| Enable of that register's data | worst placement | middle |
| --- | --- | --- |
| before, standard tools | 81.0 | 112 |
| with the start screen, standard tools (7 placements) | 87.6 | 94 |
| before, fast tools | 94.7 | 109 |
| with the start screen, fast tools | 89.5 | 102 |

It had been behind a failing placement before as well. So the cause went, in `rtl/common/pipe_reg.sv`: the data of a register that is not valid does not matter, so it need not wait for a valid word to be loaded. It is loaded whenever there is room, and only the two valid bits look at "there is a word". The proof of that register holds as it was. It is used in seven places, and the whole design came out at 19,347 LUTs, 7 fewer than before there was a start screen. The front word's enable now allows 121 MHz in the worst placement with the standard tools and 110 with the fast ones, and the spare word's is a flip-flop.

| Placements of 16 that meet 83.3 MHz | before | with the start screen | and with the register changed |
| --- | --- | --- | --- |
| standard tools | 14 (middle 89.4) | not finished: 5 of 7 | **15** (77.9 to 93.0, middle 89.7) |
| fast tools (`FAST=1`) | 16 (middle 88.9) | 13 (middle 87.6; still with the multiplier) | 14 (81.8 to 96.5, middle 90.8) |

The counts move by two or three with any change. The failures that are left are in the rasteriser's blending and the blitter's line buffer. The default seed is 15 now: 93.0 MHz with the standard tools, 96.5 with the fast ones, all other clocks met in both.

**On the board,** read back right after loading and before anything was drawn: all 76,800 words are the model's, over both links; `FB_CTRL` is 1, and no line was late. Loaded once more over a framebuffer in which every pixel was something else: the same. Since the register is everywhere, also the 73 reference pictures, the random triangles, both links and the self-test of the whole memory: all right.
