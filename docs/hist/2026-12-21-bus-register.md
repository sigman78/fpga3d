# A register between the bus and everything on it

*2026-12-21, on `main`. The first part of step 4 of `docs/light-maps.md`.*

## Why

After the texture cache was split, 9 of 16 placements had the same kind of slowest path. It began at the host
bridge's address, went through the choice of the unit and "is the other drawing unit busy?", across the chip,
and ended in the rasteriser's registers: the place in the parameter list, or the fog table's enable. Four fifths
of its time was routing. Step 4 was about to make that place a bit wider.

## What

`rtl/vgafpga_core.sv` had one register stage on the bus, on the way back. Now it has one on the way there too:
the access, and which unit it is for, reach the units out of flip-flops. An access takes three clocks and not
two. A byte on the serial link takes 280, so nobody notices.

The one thing to get right is that a unit sees each access once. An access that writes a word of a list moves
the list on; seen twice, it writes two. The register is therefore empty in the clock after an access is taken
and in the one after that, in which the bridge still holds it. Leaving out either half was tried: the
whole system's bench stops both.

The bridge's own nets have new names (`host_*`), and the registered ones kept the old (`bus_*`), so no unit
could be left on the early ones by mistake.

## What it gave

| 16 placements, the same seeds | Meet 83.33 MHz | Worst | Middle | Mean |
| --- | --- | --- | --- | --- |
| before | 15 | 82.84 | 88.64 | 88.98 |
| with the register | 15 | 83.07 | 89.61 | 89.33 |

No placement has its slowest path from the bus any more, where nine had. What the longest path into the
registers behind it allows, in the middle placement:

| | Before | With the register |
| --- | --- | --- |
| the fog table's enable | 93.7 | 101.7 |
| the place in the list | 94.8 | 107.3 |
| "start in the next clock" | 97.0 | 118.4 |
| "setting up" | 98.2 | 110.8 |

The mean hardly moved. The next paths were right behind: the filter's last sums (`tex_33`, `c_34`), and
the colour's way through the blending. Those are the design's limit now, at 94 to 99 MHz in the middle placement.

## Angles for a write-up

- Taking away the slowest path shows the second slowest. Whether it was worth it is in the table of registers,
  not in the clock.
- Rename the old net, keep the name for the new one: the compiler then finds what was forgotten.
