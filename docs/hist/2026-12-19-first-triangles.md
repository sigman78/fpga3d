# First triangles: exact edges, a depth buffer, and a bug that was not there

*2026-12-19 · Phase 5 · follows [the 83 MHz entry](2026-12-19-system-clock-83mhz.md)*

The FPGA now fills triangles with a depth buffer. A cube and an octahedron turn through each
other on the monitor at 60 frames a second, and where one pokes through the other the line
between them is decided pixel by pixel in the FPGA. The hardware matched its reference model on
the first simulation run. The longest hunt of the step was for a bug that turned out to be in
the test bench.

## Who does what

A triangle needs divisions (slopes, gradients) and then a great many additions. The split
follows that line:

- **The PC** does the divisions, once per triangle, in exact arithmetic
  (`sw/host/raster.py`). It cuts the triangle at its middle vertex into at most two
  **trapezoids**: flat top, flat bottom, one straight edge on each side.
- **The FPGA** gets 19 sixteen-bit numbers per trapezoid and only ever adds
  (`rtl/rast/`): step two edges per row, interpolate a depth per pixel.

A trapezoid rather than a triangle as the hardware's unit, because it is the simplest thing
with two edges that never change, and a triangle is at most two of them.

## Which pixels: the part that had to be exact

The rule is the usual one: a pixel belongs to a triangle if its centre is inside; a centre
exactly on an edge counts for a left edge or a flat top edge, and not otherwise. With that rule
two triangles sharing an edge share no pixel and leave no gap, in any drawing order. A 3D model
is nothing but triangles sharing edges, so a rasteriser that gets this slightly wrong shows it
everywhere, as sparkling seams.

"Slightly wrong" is what fixed-point slopes give you: add a rounded slope 200 times and the edge
is somewhere near where it should be. So the edges here do not use a rounded slope at all.

Vertex positions are rounded once, to sixteenths of a pixel. From then on everything is whole
numbers. For a row with centre `yc`, the first pixel right of an edge is
`ceil(x_edge(yc) - 0.5)`, and `x_edge` is a fraction with the edge's height as denominator. So
the edge's state is a whole pixel `x` and a remainder `e` in units of `1/d` pixel, and one row
further down is

```
e += n;  x += step;  if (e >= d) { e -= d; x += 1; }
```

with `step + n/d` the edge's slope, exactly. This is Bresenham's idea, or how one does long
division by hand. The left and the right edge use the same formula; "left edge included, right
edge excluded" comes out of drawing `x_left .. x_right - 1`.

Two details made it fit 16-bit words for any edge up to 4096 pixels tall:

- The natural denominator is `16 * dy` (sixteenths of a pixel times the edge's height in
  sixteenths), which overflows 16 bits at 256 pixels. But `n` and `d` have a common factor of at
  least 16, and can be divided by it. The remainder `e` then is not a whole number of the new
  unit any more. **It may simply be rounded down**: only whole units can ever carry into `x`,
  and the fraction that is dropped stays below one unit forever. (Three lines of argument in
  `Edge.words`; the tests would show it at once if it were wrong.)
- All of it is arithmetic modulo 2^16, so a step of -3 is just 0xFFFD and nothing needs to know
  about signs until the comparison with the surface's edges.

The edge stepper (`rtl/rast/rast_edge.sv`) is the one module with a proof: after a step,
`x_new = x + step + extra` and `extra * d + e_new = e + n` with `e_new < d`. That is the
definition of division with remainder, so it says the position has moved by exactly
`step + n/d`.

## Depth

One 16-bit depth per pixel, 76,800 of them, in block RAM. Three things worth noting:

- **What is interpolated.** Across a triangle on the screen, `z` does not change evenly, but
  `1/z` does. The PC derives the depth value from `1/z`, and then a constant gradient per pixel
  is not an approximation.
- **Half a unit.** Depth is 16.16 fixed point, and the gradients are rounded, so after 300 pixels a
  depth that should be 0 could be a hair below 0, which wraps to 65535: the nearest pixel
  becomes the farthest. Starting half a unit up fixes that, and makes cutting the fraction off
  round to nearest as well.
- **75 block RAMs behave differently from one.** The buffer is 75 RAMs of 1024 words. Each
  one's output goes into its own register, and the choice among the 75 into another: a read
  takes three clocks. The same structure gives a present: a clear writes the same address in
  all 75 at once, so clearing 76,800 words takes 1024 clocks.

## The pipeline that never stops

A pixel's life: ask the depth buffer (3 clocks), compare, and if nearer write the new depth and
the pixel. The memory write can stall for a long time (the display has priority, the SDRAM
changes rows). Stalling a pipeline with RAM reads in flight is fiddly. So this one cannot stall:
pixels that pass go into a 32-entry FIFO, and the walker counts everything between itself and
the FIFO's exit. While that count is 32 it stops walking. Nothing downstream ever has to say
"wait" within a clock.

It runs at 1.13 clocks per pixel, the 0.13 being four clocks of preparation per row. A hidden
pixel costs one clock and no memory access.

## The checks, and what they found

**The model and the PC-side setup** were tested first, without any hardware, against the
plainest statement: for every pixel, three edge equations in exact arithmetic. Also sheets of
jittered triangles over the whole surface, in which every pixel must be written exactly once.
All four failures at this stage were in the tests (a sign squared away in the test's own edge
equation; a mesh whose cells could be dented, so one diagonal lay outside; a mesh that did not
quite reach the right edge; a pixel count done in the head). The code under test was right each
time, which says something about where to look first.

**The hardware** then made the same memory writes as the model, in the same order, on the first
run: 10 tests, including parameters no triangle produces.

**Mutation tests:** 72 bugs injected, 66 caught at once. The six that got through were all gaps
in the tests, now closed: nothing drew at the two farthest depths; no surface was large enough
for a depth write past the end of the buffer to wrap onto real entries; and four in the
whole-system test, which had not read memory *during* a triangle, had not looked at the rows
where a wrong order would show, and had only ever read registers whose value was zero.

One of those is instructive. "The rasteriser does not wait for the 2D accelerator" survived
three versions of the test. A clear followed by a triangle comes out right even without the
wait, because the arbiter serves the 2D accelerator first and a clear never pauses: the
triangle's writes just queue up behind it. It took a *copy* (which pauses between its reads and
its writes) running bottom-up, with the triangle in rows it reaches late, to make the wrong
order visible. A correct result is not evidence that the mechanism under test did anything.

## The bug that was not there

In the whole-system simulation (serial line in, SDRAM model, display out) the first triangle
came out right for five rows and then its right edge ran off by twelve pixels per row.
Standalone, the same triangle was perfect.

What was tried, in order:

1. *Idle clocks between register writes*, as the serial line has: no difference.
2. *The real sizes* (320 wide, full depth buffer) on the rasteriser alone: correct.
3. *A simulator effect.* The engine picked its parameters with a small function that read a
   module variable not among its arguments, something a simulator is allowed not to re-evaluate.
   Replaced with plain slices. No difference. (Kept anyway.)
4. *Looking instead of guessing:* a monitor on the rasteriser's parameter register inside the
   system. Words 0 to 8 were right; from word 9 on, the register held words of the *next*
   trapezoid.

Bytes had been lost on the serial line. The simulated system has a 64-byte input buffer where
the board has 1024, and the new test sent everything in one go. The library has flow control
for exactly this (it counts the drawing time it has sent and asks for a reply before the buffer
can fill); the test's stand-in for the link ignored the "ask for a reply" part. And the FPGA
*had* said so: there is a status bit for "a received byte was dropped". Nobody read it.

The fix was in the test: wait where the library says to wait, and assert that bit is clear at
the end. Step 4 should have been step 1.

## Timing

The first build met 83.3 MHz on seven of eight seeds, with one path limiting all of them: "is
this row finished?" (a 16-bit comparison) feeding the walker's decisions in the same clock. It
is the same thing the 2D accelerator taught: keep "more to do" in a flip-flop, next to a
countdown. Then one more: the depth buffer's "clearing" flag drives 75 block RAMs all over the
chip and also fed `busy`, which goes to the register bus. A flip-flop in between.

| | Seeds 1–8, MHz | Meeting 83.3 |
| --- | --- | --- |
| First build | 82.6 86.4 88.0 86.4 83.4 91.7 84.4 86.4 | 7 of 8 |
| + row end in a flip-flop | 90.9 92.2 92.1 88.2 97.7 80.8 93.8 88.6 | 7 of 8 |
| + `busy` through a flip-flop | 91.2 98.3 104.6 101.6 106.1 99.7 97.2 105.8 | 8 of 8 |

After that the slowest paths are in older modules again. The design uses 78 of 208 block RAMs
and about 4,700 flip-flops.

## On the board

- `python sw/host/raster.py check`: random triangles, with rectangles between them, on the board
  and on the models; memory read back and compared. 18 rounds, about 100 triangles each, no
  difference.
- `python sw/host/raster.py demo`: 600 frames in 10.1 s, 600 displayed. Eight triangles a frame
  (the back faces are culled on the PC).
- With a third solid, 16 triangles a frame, it drops to 44 frames a second. The FPGA is idle
  most of that time. **The serial line is the limit**: 43 bytes per trapezoid at 1 Mbaud is
  about a thousand triangles a second.

## What this points to

- The wire format. Two trapezoids repeat everything the triangle's two halves share. A triangle
  described by its long edge and its two short ones would need about half the bytes, and would
  have one set of gradients, which matters more once colours and texture coordinates are
  interpolated too.
- A faster link (the USB chip does 3 Mbaud).

## Angles for a write-up

- *Bresenham for triangle edges: a rasteriser with no rounding in it, and the proof that fits
  in two lines.*
- *The remainder you may round down: making exact edge stepping fit 16 bits.*
- *A pipeline that cannot stall, and the counter that makes that safe.*
- *The bug that was in the test bench: lost bytes, a status bit nobody read, and looking before
  guessing.*
- *A test that passed for the wrong reason: why the 'wait' was invisible until a copy ran
  bottom-up.*
