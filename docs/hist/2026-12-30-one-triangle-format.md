# One way to send a triangle, and 1/w as a float

*2026-12-30. Step 2 of `../draw-calls.md`. Version 3 of the rasteriser's registers.*

## What went

A triangle could reach the FPGA in three ways: as indices of vertices, as three vertices of its own (`unindexed`), and as the finished output of a triangle setup on the PC (`pc_setup`). The library has sent only the first since the same day's step 1.
The other two are gone, and with them `RAST_PARAM`, bit 11 of `RAST_MODE`, the library's own triangle setup, and the choice of a format in every call. In lines: the RTL, library and model lost 1,230 and got 522, the tests lost 1,786 and got 671.

**1/w is a 32-bit float now.** It was a whole number, shifted by a power of two that a batch had in common. The library's part is `1 / w` as a `float32`, rounded to 20 bits. Primitive assembly takes the largest exponent of the three and moves the other two mantissas right by the difference, where it
used to move all three left until the first 1 was at the top. Any unit will do, and the vertex depends on nothing around it.

**The pictures are the same as before**, digest for digest, in all eight workloads on the RTL, and the frames take as long.

The library could send all 24 bits of the float, and did at first. It rounds to 20 again, as was decided in step 1: with 24 a few pixels change and nothing gets better, and with 20 every picture can be compared with the one before.

**One thing is less exact than it was in the library's old call for a single triangle,** `triangle()`, which made 1/w fit the nearest vertex. A filtered texture on a surface that faces the viewer, a pixel a texel, came out as the texels themselves at any distance. By a draw call it does so only where the distance is a power of two: at others the division
ends just below the exact place, and the place is cut to sixteenths of a texel, so the pixel has up to a sixteenth of the texel beside it. That is so for all draw calls since step 1, with 20 bits and with 24. A test holds it to that sixteenth. It is DEF-14 in `../gpu-spec.md`, with a way out. (Fixed later that day, in another way than proposed: `2026-12-30-whole-sixteenths.md`.)

## What the old format was good for

`pc_setup` was kept as a check: the PC's setup in 64-bit floating point beside the FPGA's. Without it the model could be wrong and the hardware agree with it. In its place is `sim/models/exact_setup.py`: edges, planes and the LOD in fractions, written from the definitions and taking nothing from the model. The tests hold the
model to it, and the hardware to the model.

25 deliberate faults to see whether that is enough: 20 in the model's setup (a centre off by a sixteenth, a reciprocal with its last bits missing, the sorting, the LOD's constant) and 5 in primitive assembly. All 25 were found, and those in the model by the model's own tests.

## Two sessions lost to a list

The first run of the ported tests took 14 GB of memory, and the kernel ended the process. The terminal was in the same systemd unit, so it ended too, with the session in it. The next session picked up the work, ran the same tests, and went the same way.

The cause was three lines in a test:

```python
places = [0]
while following := rm.vtx_next_word(places[-1], mode):
    places.append(following)
```

`vtx_next_word` says which word of a vertex comes after another, "which is not its last". Asked after the last, it goes on counting. The simulator runs Python inside itself, so what grew was a process named `rasteriser`, which looked like a fault in the hardware's simulation.

- The loop now ends at the last word, as the model does.
- `sim/cocotb/conftest.py` limits every process of a test run to 8 GB. A test that runs away fails with a `MemoryError` that names the line.
- Long runs go into a systemd scope of their own with a limit for all of them together, so that nothing else ends with them.

## Four tests that failed for other reasons

- Two counted what they had seen (mip levels, triangles drawn) and saw less, since each picture is drawn once and not once for each format. They draw more now.
- **A second texture that is switched on but not used seemed to cost 97 clocks a triangle.** It was the test: it set the mode twice for each triangle, and a write to the mode waits for the drawing, so the next triangle's setup no longer ran beside it. With the mode set once the counts are equal again.
- The system's test read back a register that its last triangle now writes.

Found on the board: **`raster.py check` stopped half way**, after five rounds that were all right. Started as a program the file is the module `__main__`, and `vertex_buffer.py` imports it a second time as `raster`; a `Texture` of the one is none for the other. The program hands over to the imported module now, and a test starts it that way.

Found on the way: `cache_study.py` had counted no fetches at all for light maps since the depth test moved in front of the texture (SPD-13): it never cleared the depth, so nothing passed. It draws without the depth test now, and gives nearly the numbers of before (267 and 204 blocks where it was 268 and 201).

## Timing and size

Both designs placed with the same 16 seeds and the fast tools (`FAST=1`): 13 of 16 meet 83.33 MHz (81.1 to 89.5, middle 86.9), where the design before has 12 of 16 (80.0 to 93.1, middle 86.6). The size is the same: 30,658 LUTs (30,644 before), 18,919 flip-flops (18,896), 175 block RAMs, 42 multipliers.

With the standard tools it looks less good: **11 of 16 (73.2 to 91.1, middle 85.4), and 14 of 16 (78.2 to 90.6, middle 86.1) before.** Four of the five failures are one path that has nothing to do with triangles: the reset, from its synchroniser through five LUTs to the address pins of the SDRAM. It is the slowest path in seven of the 16 new
placements and in one of the old. So this may be chance, but the path is worth taking out: the SDRAM controller can have the reset a clock later, from a flip-flop of its own.

The default seed was 1, which misses the clock now (81.4). It is 4: 91.1 MHz with the standard tools, 84.1 with the fast ones, all other clocks met in both.

## On the board

With seed 4 and the standard tools. All 73 pictures (8 views of each workload, 24 frames of the Quake route, its heaviest one) are the model's in every pixel; so are 17 rounds of random triangles (`raster.py check`), and the corridor of `corridor.py --compare` in one pass and in two. The demos run.

A frame in ms, from the first draw call until the FPGA has drawn it. The link answers in whole milliseconds, more or less:

| | terrain | shuffled | knot | strips | boxes | quake, 24 frames | quake, the heaviest |
| --- | --- | --- | --- | --- | --- | --- | --- |
| step 1 | 18.1 | 29.0 | 24.0 | 23.7 | 25.9 | 15.3 | 37.8 |
| now | 17.0 | 27.5 | 24.1 | 23.7 | 25.4 | 15.7 | 37.3 |

The ride through the Quake level: 59.5 frames a second (59.3 before), 98.5% of them on time.

## For a write-up

"Delete the reference implementation": what a second way of doing the same thing was good for, and how to get that without keeping it. And: why a test took the terminal with it.
