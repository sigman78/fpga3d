# Triangle setup in two stages

*2026-12-30. Step 3 of `../draw-calls.md`, SPD-14. The last step of that plan.*

## Why

Since the day before, a triangle is set up while the one before it is drawn. That helps where triangles are large. A mesh has small ones: the drawing ends long before the next one's setup, and a frame is as long as all the setups one after the other. With everything on that was 336 clocks for a small triangle: 140 for primitive assembly, which sorts the three vertices and multiplies
their attributes by 1/w, and 196 for the edges and the attributes' gradients.

These two use different units, and the first needs nothing of the second. So they can work on two triangles at once.

## How

- **Primitive assembly is a stage of its own.** Its words used to go into the parameter list, where edge setup and attribute setup then read them and wrote their results over them. Now they go only where they are read: the positions into a register, the attributes into a small memory beside attribute setup, u, v and 1/w into the ones beside the two LOD units. The parameter list has
  results only.
- **Each of these memories has two halves.** One is filled while the other is read, and they change places in the clock in which a triangle goes on to edge setup. That is when it is complete and the one before has begun to be drawn, or was rejected.
- **An index waits for the first stage only.** With one triangle in the drawing, one ready and one assembled there are three on their way. The state still waits for all of them, so nothing of it is kept twice.

**Two stages and not three.** Edge setup and attribute setup could be divided too, about half as much again to gain. A scratch version of that needed the edges' 19 words, the positions and the long edge's start a second time, and four banks in place of two halves. The version here is simpler than that and took over nothing of it but the idea.

It is one clock slower for a triangle by itself: the way from one stage to the other.

## What it brings

Eight workloads on the RTL, the same pictures digest for digest:

| Frame, ms | terrain | shuffled | optimized | knot | strips | boxes | quake, 24 frames | quake, the heaviest |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| before | 11.1 | 13.8 | 10.8 | 19.0 | 18.4 | 11.5 | 8.7 | 24.5 |
| now | 8.5 | 13.0 | 8.2 | 14.4 | 14.4 | 9.1 | 7.9 | 20.6 |
| | -24% | -6% | -24% | -24% | -22% | -21% | -10% | -16% |

`shuffled` gains least: it sends three vertices for each triangle, and there the vertices are what is waited for. Each triangle more in a row of small ones, in clocks:

| | depth only | with colours | with everything | three of four culled | the same with everything |
| --- | --- | --- | --- | --- | --- |
| before | 173 | 203 | 336 | 75 | 197 |
| now | 143 | 167 | 196 | 60 | 155 |

The first three are the second stage alone now. With most triangles culled the first is the slower one: a culled triangle in perspective still pays for all of its products (SPD-12).

## How it is tested

- Triangles of all kinds over each other, with the bench counting what the two stages did beside each other: three on their way, a rejected one with the next behind it, the culling changed and vertices overwritten while one is in setup, and an index in the first clock in which it can be taken. The test fails if one of these did not come up often enough.
- Which write waits for what, clock by clock, with four triangles; and a reset with three on their way.
- The parameter list after 900 triangles in all modes: setup's results where they belong, nothing else changed, and the assembled words in the right half.
- The LOD unit alone, with the other half being written while it works.
- **23 deliberate faults, all found:** halves mixed up, a triangle handed on too early, writes that do not wait, a reset that forgets something, culling that forgets a turn. (Two of the first list were none: one did not compile, and one cannot happen, since a triangle is rejected within 12 clocks and none is assembled in under 24.)

## Timing and size

31,088 LUTs (30,658 before), 19,032 flip-flops (18,919) and 453 small LUT memories (413); no block RAM and no multiplier more.

The same 16 seeds, placements that meet 83.33 MHz:

| | step 1 | step 2 | step 3 |
| --- | --- | --- | --- |
| standard tools | 14 (78.2 to 90.6, middle 86.1) | 11 (73.2 to 91.1, middle 85.4) | **15** (82.2 to 92.9, middle 88.9) |
| fast tools (`FAST=1`) | 12 (80.0 to 93.1, middle 86.6) | 13 (81.1 to 89.5, middle 86.9) | 11 (78.6 to 92.7, middle 87.6) |

With the fast tools fewer are good enough although the middle is higher. The five that fail do so in the fog's multiplication (three), in the FIFO of the host bridge and in the one of the blending (one each), none of which this step touches. The fog's and the
host bridge's paths were among the slowest before as well, but their worst was 84 to 86 MHz in step 2 and is 79 to 80 now. Whether that is chance or the fuller chip is not known. The fog's (from `u_fog.weight` to the colour, and from `sz[38]` to
`u_fog.amount_3`) would be the next to take: a product and what follows it in one clock. (Done the same day: `2026-12-30-fog-in-two-products.md`.)

The default seed is 1 again: 91.7 MHz with the standard tools, 92.7 with the fast ones, all other clocks met in both.

Two paths were made shorter on the way:

- **Which attribute attribute setup reads next**, and where, was worked out in one clock through nine LUTs, and with the new design was the slowest path in five placements of 16. The answer is needed only in the last of an attribute's six clocks. It comes from registers now, and costs no clock.
- **The reset of the SDRAM controller** (see `2026-12-30-one-triangle-format.md`) comes from a flip-flop of its own, a clock after everybody else's. Nobody asks for memory in that clock, and an assertion watches it.

## On the board

With seed 1 and the standard tools. All 73 pictures of the eight workloads and the Quake route are the model's in every pixel, and so are 16 rounds of random triangles and the corridor in one pass and in two.

A frame in ms, from the first draw call until the FPGA has drawn it, and the FPGA's part of it:

| | terrain | shuffled | optimized | knot | strips | boxes | quake, 24 frames | quake, the heaviest |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| step 2 | 17.0 | 27.5 | 15.3 | 24.1 | 23.7 | 25.4 | 15.7 | 37.3 |
| step 3 | 14.9 | 28.7 | 12.7 | 19.4 | 20.0 | 23.5 | 14.5 | 33.4 |
| FPGA busy, step 2 | 8.9 | 8.9 | 8.9 | 17.5 | 17.0 | 8.4 | 7.5 | 19.1 |
| FPGA busy, step 3 | 6.3 | 6.4 | 6.3 | 13.1 | 13.1 | 6.1 | 6.7 | 15.2 |

(`shuffled` waits for the PC, which was also running tests at that time: it took 14.3 ms to prepare instead of 12.0.)

A grid of 450 small triangles again and again (`bench_grid.py`), as an indexed list, triangles a second: 451,000 with depth only (360,000 before), 318,000 with everything on (235,000).

The ride through the Quake level: 59.6 frames a second and 98.4% on time, as before: it waits for the display. The FPGA is busy for 6.0 ms of a frame at the median (6.6 before), and for 15.5 in the worst one (19.3).

## For a write-up

A pipeline of two stages where there was a list that everything worked in: the work was not in running things side by side but in finding out who reads what, and giving each triangle its own copy of just that.
