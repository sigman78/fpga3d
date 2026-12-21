# Four slow paths fixed, and still 6 of 8 seeds

*2026-12-21, branch `attr-recip`. Two rounds of fixes for the slowest paths after the
reciprocal went in. Every fixed path left the list of slow ones; the count of seeds that meet
83.33 MHz did not move. The merge into `main` waits for the user's word.*

## How it came about

Attribute setup with a reciprocal (`2026-12-21-attribute-reciprocal.md`) came out at 6 of 8
seeds, one short of the project's rule of 7. The two failing seeds failed in primitive
assembly's multiplier and in the pixel engine's alpha product. The user: "fix the two slow
paths", and then "merge attr-recip into main when seeds pass".

## Round 1: the two paths that were asked for

- **Primitive assembly's multiplier** (`rast_prim_assembly.sv`). The product for S and T took
  the vertex's Q straight out of a choice of three by `k`, so the multiplier blocks had a mux
  in front of them. Q now waits in a register of its own, `mq`. It is there three clocks
  before the products are taken, and Q does not change in that state: no clock more.
- **The engine's alpha product** (`rast_engine.sv`, stage 34). The constant alpha and the
  mode's `texture` bit came from the register block, which can be far, and `texture` chose
  the multiplier's operand. The engine now takes copies of both in every clock, and the
  choice comes after the product (a part times 255 is the part, so `texture ? product :
  alpha` is the same number).

Tests pass. Seeds: 6 of 8. Both paths were gone from the slow ones (the alpha register's
worst placement went from 81.4 to 88.2 MHz). The two misses were new and narrow: seed 7 at
83.01 MHz in attribute setup's read of the parameter list, seed 8 at 83.22 MHz from the
engine's pixel FIFO into the blender's.

## Round 2: the two that came up

- **Attribute setup's read of the list** (`rast_regs.sv`). The list is 62 words in
  flip-flops that stand all over the chip, where the rasteriser's units need them. One word
  picked out of them was seven LUTs and 82 % routing. Attribute setup now reads a copy of
  its own, `attr_copy`: 64 by 16 bits of LUT memory, written with every word that the list
  is. Same clock for the address and the word as before, so the schedule did not change.
- **The engine's pixel FIFO** (`fifo_sync.sv`, `rast_engine.sv`). A block RAM's output comes
  5.8 ns after the clock on the ECP5, half of the 12 ns there are, and the blender's FIFO
  can be 50 rows away. `fifo_sync` has a new parameter `STYLE`, which is the storage's
  `ram_style` attribute and changes nothing else; the engine's 64-deep FIFO has
  `"distributed"`, so its storage is in LUTs and its output in flip-flops (0.5 ns).

Synthesis mapped both as meant: 156 block RAMs (were 158), 175 LUT memory cells. Tests pass,
and `make check` with the 15 proof files.

Seeds: 6 of 8 again. Both paths gone. Seeds 1 and 4 now fail, at 80.35 and 81.08 MHz, on one
and the same kind of path: the vertex buffer's block RAM output straight into primitive
assembly's registers (`key`, `q`), one hop, 5.83 ns out of the RAM and about 6 ns of wire.

## The numbers

| | Seeds that meet 83.33 | Slowest to fastest | Middle | Mean |
| --- | --- | --- | --- | --- |
| `main`, bounded division | 7 of 8 | 79.67 to 87.34 | 85.28 | 84.80 |
| Reciprocal, as built | 6 of 8 | 81.36 to 88.26 | 84.77 | 84.51 |
| Round 1 | 6 of 8 | 83.01 to 89.00 | 85.70 | 85.71 |
| Round 2 | 6 of 8 | 80.35 to 89.14 | 86.03 | 85.11 |

## What it says

- **The count is at the mercy of the placement.** The design's middle is about 2.5 MHz above
  the target and a placement moves a path by more than that. Whether it is 6 or 7 of 8 is
  chance at this margin; `main` had its 7 with a slowest seed worse than any here.
- **The branch is not slower than `main`.** Mean and middle are the same or a little better
  in every row.
- **Fixing the slowest path of a seed shows the next one.** That is what two rounds did. A
  path that is slow in one placement of eight is not worth a third round.
- **One path is different.** The vertex buffer's output into assembly is among the 20
  slowest in 7 of 8 placements, and it is the slowest path of four seeds in round 2. It is on
  `main` too. Its fix is a register at the RAM's output, which costs assembly a clock for
  each group of reads: a few clocks of the 320 a triangle. That is a change to assembly's
  clocks, so it is the user's to decide, and it belongs with assembly's rework, which is
  next on the list anyway.

## What went wrong

- I expected two fixes to buy a seed. They bought none: I had read "the slowest path of a
  failing seed" as "what stands between 6 and 7", when at this margin the next path is 0.3
  MHz behind it.
- Verilator took the new `STYLE` parameter for unused (it does not read attributes); it has a
  lint comment now.

## Angles

- The lottery of placements: how to tell a slow design from an unlucky seed (the table of
  registers that are slow in most placements does it; the count of passing seeds does not).
- A block RAM's output is half a clock late: where a small FIFO is better off in LUTs.
