# Perspective: one division per pixel, done as a reciprocal and two multiplications

*2026-12-19 · Phase 6, part 3 · follows [textures](2026-12-19-textures.md)*

A tiled floor runs from the screen's lower edge into the distance under the turning crate, and
its joints are straight lines that meet at the horizon. With `--affine` the same floor is two
triangles with a kink between them, and the tiles swim when anything moves.

| With perspective | Without |
| --- | --- |
| ![with](2026-12-19-perspective-with.png) | ![without](2026-12-19-perspective-without.png) |

(Both pictures are the reference model's, not photographs of the monitor: the model draws what
the board draws, word for word, which is the point of having it.)

This entry is about what the division divides, how it fits into a clock, and what the checks
turned up, including two places where the mistake was in what I expected.

## The decision, and the order of what comes after

The user's question was what the best next phase would be, given that perspective touches the
choice of mip level, which touches filtering, and that textures should one day come from the
SDRAM through a proper cache. The answer we settled on: perspective next and alone, then MIP
levels in the texture store as it is, then a faster serial line, then the cache. Reasons:

- Perspective and mip levels change which pixels are drawn; a cache must not. With the cache
  last, it is checked against a model that has stopped moving: same writes, other memory.
- A cache needs mip levels to be any use. Without them a texture seen small is read all over,
  and every pixel is a miss.
- The cache is the only one of the four that breaks "the pipeline never stops".
- At 13 triangles a frame, which is what the serial line carries, nothing needs more than a
  few textures a frame anyway.

## What is divided

Across a flat triangle on the screen, u and v do not change evenly, but u/w, v/w and 1/w do (w
is the distance from the eye). So those three are interpolated, with the adders that
interpolate everything else, and each pixel divides the first two by the third. The names are
S, T and Q.

Two things about them are different from every attribute interpolated so far.

**They cannot wrap.** Until now u and v were sums that were allowed to overflow: the texture
repeats, so only the lower bits matter, and the lower bits of a sum do not depend on the upper
ones. The parameter words had 32 bits and the hardware kept 24. A quotient's lower bits depend
on every bit that goes in. So S and T are kept at 32 bits, and they must be the true values,
which sets a limit on u and v where there was none: 4096 texels either way. To stay well
inside it for a texture that repeats many times, the PC first moves the three vertices' u (and
v) by a whole number of textures, towards 0. That is the same freedom as before, used once per
triangle on the PC instead of once per pixel by overflow.

**Only their ratio matters.** S / Q does not change if both are multiplied by the same number,
so the PC is free to choose that number per triangle, and chooses it so that Q is 2^31 at the
vertex nearest the eye. The division is as precise as Q is, and this way Q has 31 bits where
it is largest and still 19 at the far end of a triangle whose far vertex is 4096 times as far
as its near one (more than that the library refuses). The Voodoo's registers have 1/w as a
fraction of 1 with a fixed point, so its precision falls with distance from the eye; here it
falls only with depth *within one triangle*.

The formats that came out of that: Q is unsigned, S = u × Q / 4096 is signed, so that
u = 4096 × S / Q. The 4096 is there for the old meaning to survive: with Q = 2^28, S is u in
16.16 fixed point, exactly what was sent before perspective existed.

## One path again

A triangle without perspective goes through the divider like any other. The hardware sets its
Q to 2^28; S is then plain u, and a division by a power of two is exact. So there is no
second way round the divider, no multiplexer after it, and every texture test written before
this step is now a test of the divider too. They all passed unchanged, which says something
none of the new tests can: that the old meaning of every bit of u and v survived.

## A division that fits

Dividing takes a clock per digit; multiplying takes one clock in the chip's multiplier blocks,
of which 6 of 156 were in use. So: one division, for 1/Q, and two multiplications by it.

And the one division is kept small by bringing Q to a fixed size first
(`rtl/rast/rast_persp.sv`):

1. Count the zero bits above Q's first 1 (one clock).
2. Shift Q left by that many, so its top bit is 1. Shift S and T by the same number, which
   changes nothing about S / Q. Keep the upper 16 bits of Q and 18 bits of S and T (one clock).
3. r = 2^31 / (those 16 bits), between 32768 and 65536 (`rtl/rast/rast_recip.sv`, 16 clocks).
4. S's and T's 18 bits times r, in one 18×18 multiplier block each. Bits 27..16 of the
   products are u and v, in sixteenths of a texel (one clock).

That is floating point, arrived at from the other side: the count is the exponent, the 16
bits are the mantissa, and only the mantissa needs dividing. The count is also, give or take a
constant per triangle, log2 of the distance, which is the number the choice of mip level will
want per pixel. It is not wired out yet.

The reciprocal is long division as on paper, in binary, one digit per pipeline stage. Since
there are as many stages as digits, a new division starts every clock. A stage holds the
digits so far and what is left; the next digit is 1 if the divisor goes into twice what is
left. The dividend is always 2^31, so there is nothing to bring down but zeros, and the first
stage can produce the two top digits at once.

**How good.** Exact (the true quotient, rounded down to a sixteenth of a texel) when Q is a
power of two. Otherwise up to one more sixteenth too small, because S is cut to 18 bits before
the multiplication, and off by up to one part in 32768 either way, because Q is cut to 16
bits and r is rounded down (they pull in opposite directions). A test with 100,000 random
divisions holds the result to exactly that band, and checks that it reaches both ends of it.
A second multiplier per coordinate for S's lower bits would take the extra sixteenth away; the
chip has the blocks, and it is not built, because a thirty-second of a texel on average is
nothing one can see.

## Nineteen more stages, and the FIFO that had to grow

The pixel pipeline is 31 stages now (it was 12, and 5 before textures). As last time, nothing
about the flow control changed: the pipeline cannot stall, the walker counts the pixels
between itself and the memory and stops itself.

One number did have to change. The walker stops when that count reaches the size of the FIFO
at the pipeline's end, which was 32. With 31 stages in front of it, the count is at 31 before
the first pixel has even arrived at the FIFO, so the walk would keep stopping with the FIFO
empty. It is 64 now. I measured what leaving it would have cost, expecting a lot: 1.182
clocks per pixel instead of 1.150, three per cent. The limit was only just in the way. Still
wrong, but worth knowing that the walk degrades gently there.

Everything else about a pixel (address, depth, colour, dither number) waits in plain
flip-flops next to the divider, 19 stages of about 90 bits. That and the divider are the
3,400 flip-flops this step added.

## What the checks found

- **The model first.** `perspective()` in the model is the hardware's steps in six lines of
  Python. Tests that do not use it to say what must come out: every division by a power of
  two is exact; all 32,768 reciprocals satisfy r × d + remainder = 2^31; random divisions
  against exact fractions; a rectangle that is a floor seen from its near end, where the row
  halfway down the screen must show the texture's row two thirds down (v = 2f / (1 + f)), the
  same across both triangles; and random triangles with any distances at the vertices against
  the exact quotient of two planes. The exact-result texture tests from last time (pixel for
  texel, enlarged two, four and eight times, repeating) now also run with all three vertices
  at the same distance, 1, 3, 0.37 and 1000, which must change nothing, and changes nothing.
- **Four of the new tests failed at first, all through mistakes of their own.** One is worth
  keeping: I wrote that r lies between 32769 and 65536. The test that tries all of them said
  otherwise: 2^31 / 65535 is 32768, with exactly 32768 left over.
- **The proof** (`formal/rast_recip.sby`). Every stage satisfies
  digits × divisor + rest = 2^(15 + stage), with the rest below the divisor, so at the end
  r × d + rest = 2^31, which is what "divided, rounded down" means. Multiplication is what
  such a prover is worst at, so the per-stage statement does not multiply: the proof carries
  its own product along, built the way the quotient is (doubled, plus the divisor when the
  digit is 1), and only one statement at the output says that this is r × d. The pipeline has
  no feedback, so a proof that looks at 17 clocks in a row has seen everything. 3 minutes 20,
  nearly all of it on the one multiplication.
- **A cover statement that could not be reached.** Next to the proof I asked for a trace in
  which the remainder is as large as it can be, d - 1. The tool said there is none. It is
  right: then d would divide 2^31 + 1, which is 3 × 715,827,883, and the second factor is a
  prime far too large to be d. The largest remainder there is turns out to be d - 2 (for
  d = 33025). Asking for an example is a cheap way to find out that one's picture of a module
  is wrong.
- **A test that is a proof.** The reciprocal has 32,768 possible inputs. The unit test
  (`sim/cocotb/test_rast_persp.py`) feeds the hardware every one of them, a new one each
  clock. For that part nothing is left to chance.
- **The hardware** matched the model on the first run: the three tests of the division on its
  own, and all 17 of the whole rasteriser, in both builds of the texture store.
- **`make check` found the one thing I forgot**: the test of the whole core lists its source
  files itself, and did not have the two new ones.
- **Mutation tests**: 69 bugs injected into copies, 67 caught. The two that got through:
  - In the divider, "is the difference negative?" looked at bit 17 of an 18-bit number; the
    mutant looked at bit 16 and passed everything. It was right to pass: the difference is
    always between -d and d, so the two bits are always equal. The 18th bit was never needed,
    and is gone. A surviving mutant is sometimes a finding about the code and not about the
    tests.
  - A distance of 0 must be refused. The mutant let it past the check meant for it, and the
    next check (vertices too far apart) refused it instead, with the wrong reason. The test
    only asked for a refusal; it asks for the reason now.

  And one thing about the tests' behaviour and not their strength: four mutants that changed
  where the parameter list ends were caught at once by the register test, and then kept the
  simulator busy for a quarter of an hour until I stopped them. With the list out of step the
  hardware takes later words for triangles of up to 65,535 rows, and the simulator's test
  runner goes on to the next test after a failure. Those four were run again with the
  register test alone to see the failures themselves.

## Timing

| | Seeds 1–8, MHz | Meeting 83.3 |
| --- | --- | --- |
| Textures (before this step) | 87.7 90.5 90.5 89.6 91.8 92.4 83.0 92.5 | 7 of 8 |
| With perspective | 96.7 95.2 89.1 93.1 89.9 92.0 94.5 94.9 | 8 of 8 |

I looked at the slowest path of two builds with the default seed (before and after the
18th bit went). In one it ran from the display's line fetch through the memory arbiter to the
rasteriser's output register, as it has since the 2D accelerator (2.5 ns of logic, 8.8 ns of
wires); in the other it was the second step of the bilinear filter, from the last step. Neither
is in the new arithmetic: a divider stage is a 17-bit subtraction. I have no explanation for
the seed that used to miss now passing other than that every placement is a new throw of the
dice.

Resources: 11,400 flip-flops (8,000 before), 12,500 logic cells (10,900), 8 multiplier blocks
(6), 142 block RAMs (unchanged: the FIFO of 64 is in logic cells).

## On the board

- `raster.py check`, 8 rounds of about 90 random triangles, now with perspective on some of
  the textured ones (vertices up to 300 times as far as the nearest), read back and compared
  with the models: no difference.
- `raster.py demo`: the floor is two triangles, 91 bytes each, and with them the serial line
  is full. Frames drawn per second, 300 to 600 frames each:

  | Scene | Frames a second |
  | --- | --- |
  | two solids, no floor | 59.5 |
  | one solid and the floor | 59.5 |
  | two solids and the floor | 49.2 |

  Two solids and the floor are 1,224 bytes a frame on average and 1,515 at most, before the
  clears and the page flip; at 1 Mbaud a sixtieth of a second carries about 1,660. The PC's
  own arithmetic is 1.25 ms a frame.
- The first floor was a rectangle 16 units wide, which on the screen reaches 500 pixels beyond
  either side. The rasteriser steps through pixels beyond the sides one a clock without
  drawing them, and the library, adding up how long the FPGA must be busy, stopped to wait for
  it within every frame: 46.6 frames a second. The floor is now as wide as the screen shows
  at each end and no wider (a trapezoid in space), 49.2. Cutting triangles off at the
  screen's sides on the PC would do the same for any triangle; it is not built.

## What is not built

- **Mip levels**, next. The far rows of the floor show why: each pixel there picks one texel
  out of a dozen, a different one next frame, and the tiles shimmer.
- **The count of leading zeros as an output** of `rast_persp`, which mip levels will use.
- **A second multiplier per coordinate**, for the extra sixteenth (see "How good").
- **Clipping on the PC**: against the screen's sides (see above), and against a plane in front
  of the eye. A triangle with a vertex behind the eye has no sensible w there; the library
  refuses w ≤ 0, and the demo keeps everything in front.

## Angles for a write-up

- *Sums may overflow, quotients may not: what perspective did to a texture coordinate that
  used to wrap for free.*
- *Normalise, divide a little, multiply: floating point built by accident, and the exponent
  turns out to be the mip level.*
- *Divide by one: keeping a single path so that every old test exercises the new divider.*
- *The cover statement that could not be reached, and the prime behind it.*
- *32,768 inputs: when a test is a proof.*
- *A proof that avoids multiplying until the last line.*
