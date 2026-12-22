# Routing congestion: where the wire was, and the block RAMs put in groups

*2026-12-21, branch `ram-groups`. Routing took between a minute and a half and twenty
minutes a seed, and one seed never routed. A dump of the placement showed that four tenths
of all the wire was the read data of two memories built of block RAMs. The choice among
their RAMs now happens in groups of four that stand side by side. Every seed routes in a
minute and a bit, the typical placement is 3 MHz faster, and a round of 16 seeds takes
three and a half minutes.*

## How it came about

After the timing work on the reciprocal (`2026-12-21-timing-after-reciprocal.md`) a run of
16 seeds waited 55 minutes on one router that did not converge. The user: "Why we are so
slow on that iterations? Is there anything to improve turnaround velocity?" The measurements
said: synthesis 30 s, placing 2.5 minutes, routing anything from 94 s to 20 minutes. Four
proposals, the last of them "find the congestion". The user: "yes, set 15 min limit and look
into the congestion". The limit is `SEED_MINUTES` in the Makefile (commit 0e480ce).

## Looking

nextpnr runs a Python file before routing. A short one wrote out every cell's type and
place and every net's cells, and stopped the run there. Two placements were dumped: seed 15,
the one that never routed, and seed 11, the quickest (94 s).

- All the logic, 35,676 cells, sat in the right 56 % of the chip; the left 40 % was almost
  empty.
- 156 of the 208 block RAM sites were used, in all four RAM rows and over the whole width:
  the depth buffer 75, the texture cache's words 64, everything else 17.
- Wire, as the sum over all nets of half the perimeter of the box around the net's cells:
  317,474 tiles for seed 15, 246,169 for seed 11. The one that did not route had 29 % more
  wire and nearly twice the peak demand.
- By signal, with the indices taken off the names, the list began:

| Signal | Nets | Share of all wire, seed 15 | seed 11 |
| --- | --- | --- | --- |
| the depth buffer's RAM outputs to their registers | 1,200 | 14.8 % | 11.2 % |
| the cache's registers to the choice among them | 1,024 | 12.3 % | 9.5 % |
| the cache's RAM outputs to their registers | 1,024 | 10.6 % | 7.8 % |
| the depth buffer's registers to the choice among them | 1,200 | 5.3 % | 5.1 % |
| next: the engine's queue | 192 | 2.4 % | |

So 44 % of the wire in the bad placement, and 36 % in the good one, was read data on its
way from 139 RAMs to two places. The address and write buses, which go to all the RAMs too,
were under 1 % each: they are few nets with many ends, and the read data is many nets.

Each memory had been built for speed: a block RAM's output is
late, so each RAM got a register of its own, and the choice among the registers a second
one. That is right for the clock and wrong for the wires: every RAM's 16 bits travel the
whole way to where the choice is.

Two things were tried on the tool's side first and gave nothing: the placer's density
option (`--placer-heap-beta` 0.75 and 0.60) placed every seed exactly as the default does,
and the other router had already failed to converge on three of four seeds.

## The change

`rast_depth.sv` and `rast_texram.sv`: the first register now takes the choice among the
four RAMs of a group, by the low two bits of the RAM's number; the second register takes
the choice among the groups. The depth buffer has 19 groups, each quarter of the cache 4.
The latency is the same three clocks, so nothing around the memories changed. The design
has 1,664 flip-flops fewer (12,881).

**First try: the RTL alone. 0 of 16 seeds, middle 76.2 MHz.** Every seed failed in the
same place: from a RAM to its group's register. The placer had no reason to put a group's
four RAMs together and did not: in the middle case they were 51 tiles apart, some in
different rows. A late output, a choice and a long wire do not fit in 12 ns. Total wire had
gone down (239,362 for seed 15), but that is no use if the clock is missed.

**Second try: the RAMs given their sites. 0 of 16, middle 74.8 MHz.**
`scripts/ram_floorplan.py` is a hook that nextpnr runs before placing. It finds the block
RAMs of the two memories by name and gives each group four sites side by side in a row:
the cache's groups in the two upper rows from the right, the depth buffer's in the two
lower ones. Routing dropped to 58 to 82 s on every seed, and the memories were gone from
the slow paths. What failed now, in all 16, was the UART's FIFO to the bridge: the fixed
RAMs had taken every site near the logic, and the FIFO's RAM, which the placer places
itself, landed at the far side. Without that one path the seeds stood at 81 to 90 MHz.

**Third try: four sites a row left free at the right end. 15 of 16, middle 91.7 MHz.**

| | Before | After |
| --- | --- | --- |
| Seeds that meet 83.33 MHz | 15 of 16 (one never routed) | 15 of 16 (one at 80.16 MHz) |
| Slowest, middle, fastest | 84.65, 88.54, 90.54 MHz | 80.16, 91.66, 94.15 MHz |
| Mean | 88.02 MHz (of 15) | 90.96 MHz (of 16) |
| Router1, a seed | 94 to 1,201 s; one over 55 minutes | 50 to 86 s |
| `make seeds` with 16 seeds | 15 minutes and more | 3 min 19 s |
| All wire, seed 15 / seed 11 | 317,474 / 246,169 | 176,578 / 156,553 |
| of it the two memories' read data | 44 % / 36 % | 9 % / 9 % |

The one seed that misses (15) does so in the blender, from its waiting FIFO's RAM into the
mixing stage: a path that is slow in all 16 placements now (middle 93.6 MHz) and the first
candidate for the next round, with the engine's trilinear mix (`tex_33`, middle 95.1).

`make check` passes (lint, video simulation, tests, 15 proof files). On the board, SRAM
load, bitstream seed 7 at 90.29 MHz: the check against the model passes in the four
formats, 20 rounds each; the benchmark and the demo give the same numbers as before
(indexed strips with everything 17,202 triangles a second, the demo 2.80 ms busy a frame),
as they should: the clock and the latencies are the same.

## Later the same day: room for the small RAMs

After another change one seed of sixteen failed again in the UART FIFO's RAM, at 75 MHz.
The first fix tried was the obvious one, a fixed site for that FIFO's two RAMs among the
four kept free: 10 of 16, the blender's FIFO now too far in six seeds. Eight free sites at
the end of each row in place of four: 14 of 16. One free site after every two groups, all
along each row, besides the four at the end: 16 of 16, 86.34 to 94.32 MHz, middle 91.56.
The seventeen RAMs that are not in groups each want to stand next to their own logic, and
that logic is not all at one end.

## What it says

- The time a router takes is a measurement of the design. It was read as bad luck of some
  seeds for a day.
- Wire is counted in nets, not in ends. Buses that go to all 139 RAMs were not the problem;
  2,224 nets that each go from one RAM to one far register were.
- A structure can be right for the clock and wrong for the wires, and the placer will not
  say so. The fix needed both a change of the structure and telling the placer where the
  RAMs go; each half alone was worse than doing nothing.
- A fixed placement takes room from what is not fixed. Leave some.

## What went wrong on the way

- The RTL change was built and tested before anyone looked at where the placer puts a
  group's RAMs. A look at the first dump would have told: the RAMs of one memory were
  already scattered over four rows.
- The first version of the hook filled the rows from the logic's end without a thought for
  the 17 other RAMs.
- A probe hook seemed to print nothing, and ten minutes went on that. It ended with
  `os._exit`, which does not flush what was printed into a file.

## Angles

- The hook names cells by their path in the design (`u_depth.g_bank[n]`,
  `u_cache.g_quarter[q].u_words.g_block[n]`). Rename those and it finds nothing; it then
  stops the run with a message. It does not notice a memory that changed its size or its
  grouping, as long as the names still match.
- The hook with the old per-RAM registers was not tried. It might have been enough by
  itself for routing, though each word would still cross to the far choice.
- The other router was only tried on the congested design. With the wire nearly halved it
  may converge now, and it was three times quicker where it did.
- The clock could go up: the middle placement has 8 MHz of room, the slowest register's
  best placement is at 100 MHz.
