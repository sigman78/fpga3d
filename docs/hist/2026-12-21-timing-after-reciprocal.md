# Timing after the reciprocal: from 6 of 8 seeds to 15 of 16

*2026-12-21, branch `attr-recip`. Four slow paths fixed in two rounds without moving the count
of seeds that meet 83.33 MHz; then the vertex buffer got a register on either side in
primitive assembly, and the count went to 15 of 16 with the typical placement 3 MHz faster.
Two more changes were tried and thrown away because they made it worse.*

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

## Round 3: the vertex buffer's word through a register

The user, asked whether to merge at 6 of 8 or to fix that path first: "go for attribute setup
slowest path, need to restore pnr success rate and try to get higher mhz". (Attribute setup's
own paths were all above 94 MHz by then; the path that failed was the vertex buffer's output
into primitive assembly, and that is the one I took.)

A look at each placement's slowest registers said what to expect: without the vertex
buffer's readers, all eight placements of round 2 would have met the clock.

`rast_prim_assembly.sv` was rewritten around its reads:

- The RAM's word goes into a register, `rd_q`, before anything is done with it.
- What a word is for (a half of a key, of 1/w, of u or v, or a word to copy into the list)
  goes along in registers beside it, so the data side no longer counts clocks to know whose
  word it has.
- Words are asked for one after another with nothing in between, and those for one step
  while the step before still works: six clocks for each of u and v, where it was seven.

The extra clock of the register cost nothing that way: 23 clocks with depth only, as before,
and in perspective 8 fewer (95 with everything on, was 103). The test compares every word
with the model as before.

Seeds: 7 of 8 (80.08 to 91.67, middle 89.17, mean 88.31). With sixteen seeds for a steadier
count: 13 of 16. The three misses were three different paths: assembly's address *into* the
vertex buffer (my rewrite had left a mux of seven LUTs in front of the RAM's address pins),
the handshake from the texture cache's state into the blender's FIFOs, and the engine's
trilinear mix.

## Two changes that made it worse

Both were measured with sixteen seeds and thrown away; neither was committed.

- **The blender's waiting FIFO in LUTs**, like the engine's pixel FIFO in round 2: 2 of 16
  seeds, middle 78 MHz. The FIFO of finished pixels next to it, which was not touched,
  became the slowest path in every placement.
- **The blender's reads by the cache's busy flag of a clock ago** (one register, to cut the
  handshake chain): 11 of 16, middle 84 MHz. The chain it aimed at was gone, and the same
  FIFO of finished pixels was the slowest path in 11 placements.

A FIFO in LUT memory reads without a clock: its read address is "the next word if this one
is taken", so everything that decides "taken" stands in front of the memory. Where that is a
register (the engine's FIFO) it is fast; where it is the memory's `ready`, coming through the
cache and the arbiter, it is the longest path there is, and it gets longer when the logic
around it is moved about. The cure would be in `fifo_sync` (read both candidates and choose
late), not around it. Not done.

## Round 4: the vertex buffer's address from a register

`rd_at` is a register now too, so the RAM has one on either side and neither way to it
passes through logic. A word is in `rd_q` three clocks after it is asked for. The first key
is asked for in the clock of `go`, so the keys take no longer; copying waits one clock more
before the end, and so does 1/w: 24 clocks with depth only (was 23), 97 with everything
(103 before the day's work), 111 at most.

Seeds, sixteen: every placement that finished meets the clock, 84.65 to 90.54 MHz, middle
88.54, mean 88.02. One did not finish.

## The seed that did not finish

Seed 15's routing did not come to an end: after 55 minutes it was still moving the same
6,300 overused wires about, and the whole run waited for it (the user: "something is
hanging?"). I stopped it. It is counted as a seed that does not meet the clock: 15 of 16.

`make seeds` now stops a placement after 40 minutes (`SEED_MINUTES`), and the table counts a
seed without a result as a failure and says so. Before, it left such a seed out, and the
line would have read "15 of 15".

## The numbers

| | Seeds that meet 83.33 | Slowest to fastest | Middle | Mean |
| --- | --- | --- | --- | --- |
| `main`, bounded division | 7 of 8 | 79.67 to 87.34 | 85.28 | 84.80 |
| Reciprocal, as built | 6 of 8 | 81.36 to 88.26 | 84.77 | 84.51 |
| Round 1 | 6 of 8 | 83.01 to 89.00 | 85.70 | 85.71 |
| Round 2 | 6 of 8 | 80.35 to 89.14 | 86.03 | 85.11 |
| Round 3, eight seeds | 7 of 8 | 80.08 to 91.67 | 89.17 | 88.31 |
| Round 3, sixteen seeds | 13 of 16 | 78.38 to 91.67 | 88.40 | 87.03 |
| Round 4, sixteen seeds | 15 of 16 | 84.65 to 90.54 | 88.54 | 88.02 |

(Round 4's speeds are of the 15 placements that finished.)

## What it says

- **One path was the design's, the others were the placement's.** Rounds 1 and 2 fixed the
  slowest path of each failing seed and changed nothing, because each was slow in one
  placement of eight. The vertex buffer's two sides were slow in most placements, and
  fixing them moved the middle by 3 MHz and the count from 6 of 8 to 15 of 16.
- **The table of registers that are slow in many placements finds such a path; the count of
  passing seeds does not.** After round 2 I wrote that the count was chance at this margin.
  That was true of the count and wrong as a conclusion: the table already showed the vertex
  buffer's readers slow in 7 of 8.
- **Eight seeds are few.** Round 3 was 7 of 8 and then 13 of 16.
- **What limits now** is the engine's texture filter: the trilinear mix (`tex_33`) is under
  90 MHz in 5 of 15 placements and is the slowest path of five. Its fix is a pipeline stage
  or a flatter sum in the engine, which is a larger step than these.

## What went wrong

- Rounds 1 and 2: I took "the slowest path of a failing seed" for "what stands between 6
  and 7".
- Two changes made things worse (above). Both looked like the changes that had worked.
- My first rewrite of assembly moved the slow path from the RAM's output to its address.
- I started 32 placements, a synthesis and the tests at once on a machine with 30 GB: the
  system stopped all three. A placement takes about 0.9 GB; sixteen at once is what fits
  beside the tests.
- A hung seed held the last run for half an hour before the user asked.
- Verilator took the new `STYLE` parameter for unused (it does not read attributes); it has a
  lint comment now.

## Angles

- The lottery of placements: how to tell a slow design from an unlucky seed.
- A block RAM's output is half a clock late, and its address wants a register too: a RAM
  that is far away needs one on either side.
- Where a small FIFO is better off in LUTs, and where that makes it the slowest thing there.
- A read with what it is for travelling beside it, in place of a state machine that counts.
