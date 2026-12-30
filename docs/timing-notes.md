# Timing and placement notes

What was tried on this design to make it meet its clock and to make place and route quick,
with what each thing gave. Everything here was measured: ULX3S 85F (LFE5U-85F, speed 6),
yosys with yosys-slang, nextpnr-ecp5 0.11.1, system clock 83.33 MHz, about 21,000 LUTs,
12,900 flip-flops, 156 of 208 block RAMs, 32 multipliers. The stories behind the numbers
are in `hist/2026-12-21-timing-after-reciprocal.md` and
`hist/2026-12-21-routing-congestion.md`.

## How to find what to fix

1. **Run 16 seeds, not 8, and read the table of registers before the list of seeds.**
   `make seeds SEEDS="1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16"` ends with a table: for each
   register, in how many placements it is among the 20 slowest, and what its longest path
   allows in the worst, the middle and the best placement. A register that is slow in most
   placements is the design's fault and not the placement's; fix the one at the top.
2. **Do not chase each failing seed's worst path.** Two rounds of that left the result at
   6 of 8. The table had named the real path (the vertex buffer's readers, slow in 7 of 8)
   from the start.
3. **The count of passing seeds out of 8 is noisy** by one or two. Sixteen seeds and the
   middle MHz say more.
4. **Long or uneven routing times are a finding.** Router1 took between 94 s and 20 minutes
   on the same netlist, and never finished on one seed: that was congestion, and once it
   was fixed every seed routed in 50 to 86 s.

## What worked in the RTL

| Change | Where | What it gave |
| --- | --- | --- |
| A register straight after a block RAM's output, and the RAM's address from a register | `rast_prim_assembly.sv` (the vertex buffer) | 6 of 8 seeds to 13 of 16 (the output), then 15 of 16 (the address) |
| A register in front of a multiplier's operand when the operand is chosen by a mux | `rast_prim_assembly.sv`, `mq` | that path gone from the slow ones |
| A copy of far control registers next to the stage that uses them, and the choice after the product, not before it | `rast_engine.sv`, now `alpha_35`, `texture_36` | the alpha register's worst placement 81.4 to 88.2 MHz |
| A multiplication alone in its clock: the product into a register, then the sum and the choice | `rast_engine.sv`, stages 34 to 37 | the colour's product: worst placement 82.5 MHz and both failures of 16, to no longer among the slow; 14 of 16 seeds to 16 |
| A small memory written beside the register file, for a reader that otherwise chose among all the registers | `rast_regs.sv`, now `attr_verts` | that path gone from the slow ones |
| What comes next worked out ahead, into registers, where the answer is needed only every sixth clock | `rast_attr_setup.sv`, `rd_next`, `next_at` | nine LUTs in a row, the slowest path in 5 placements of 16, to none |
| A reset of its own, a clock later, for a unit at the other end of the chip | `vgafpga_core.sv`, `rst_mem` | the slowest path in 7 placements of 16, to none; 11 of 16 seeds to 15, together with the row above |
| `c + (F - c) * w` as `c * (1 - w) + F * w`: the products need no difference first, so product and sum have a clock each | `rast_engine.sv`, the fog; the same idea in `rast_fog.sv` | the slowest path in 3 of the 5 placements that failed, to none; 12 of 16 seeds to 14 with the standard tools, 15 to 16 with the fast ones |
| Data registers that load whenever there is room, not only when a valid word comes: a late "valid" then reaches two flip-flops and not the enable of every bit | `pipe_reg.sv`, the form with `REGISTER_READY` | the PC's way to the memory: middle 94 to 128 MHz, worst placement 88 to 121; 98 LUTs less |
| The choice among four block RAMs before the first register, with the four RAMs placed side by side | `rast_depth.sv`, `rast_texram.sv`, `scripts/ram_floorplan.py` | middle 88.5 to 91.7 MHz; routing 4 times quicker and even |

Two things to know about the ECP5's block RAM (`DP16KD`):

- Its output arrives 5.8 to 6.3 ns after the clock, half of a 12 ns period, before any
  wire. Whatever follows it in the same clock has to be short and near: a register, or one
  level of choice among RAMs that stand next to each other.
- Registers on both sides cost latency. In a state machine, ask for the words ahead of
  their use and one after another, with a tag travelling beside each read that says what
  the word is for when it arrives. Primitive assembly got shorter that way (96 clocks with
  everything), not longer.

## Memories made of many block RAMs

The depth buffer is 75 block RAMs and the texture cache's words are 64. The chip has four
rows of 52 RAM sites (y = 22, 46, 70, 82) across its whole width, and the logic packs into
one half of it. With a register for each RAM and one wide choice after them, every RAM's
16 bits went from wherever the RAM stood to where the choice was made: 35 to 43 % of all the
wire in the design was this read data.

The fix has two halves and needs both:

1. **RTL:** the first register takes the choice among a group's four RAMs (by the low two
   bits of the RAM's number, registered), the second the choice among the groups. Same
   latency as before: three clocks after the address.
2. **Placement:** `scripts/ram_floorplan.py`, a hook that nextpnr runs before placing
   (`--pre-place`), gives each group four sites side by side in one row. The Makefile passes
   it for `make seeds` and for the bitstream. It finds the RAMs by their names in the
   design and stops the run if it finds none for one of the memories.

| Variant | Seeds that meet 83.33 MHz | Middle MHz | Router1 |
| --- | --- | --- | --- |
| A register for each RAM (before) | 15 of 16, one never routed | 88.54 | 94 to 1,201 s |
| Groups of four, RAMs left to the placer | 0 of 16 | 76.22 | about 190 s |
| Groups of four, sites fixed, every site at the logic's end taken | 0 of 16 | 74.78 | 58 to 82 s |
| Groups of four, sites fixed, 4 sites a row left free at the logic's end | 15 of 16 | 91.66 | 50 to 86 s |
| The same, and the UART FIFO's two RAMs fixed in two of those four | 10 of 16 | 87.56 | |
| 8 sites a row left free at the logic's end | 14 of 16 | 93.12 | |
| 4 free at the end and one more after every two groups along the row | 16 of 16 | 91.56 | 54 to 69 s |

Wire, as the sum over all nets of half the perimeter of the box around a net's cells, in
tiles, for the placement that never routed (seed 15) and the one that routed quickest
(seed 11):

| Variant | All wire, seed 15 | of it RAM read data | All wire, seed 11 | of it RAM read data |
| --- | --- | --- | --- | --- |
| A register for each RAM | 317,474 | 140,765 (44 %) | 246,169 | 89,164 (36 %) |
| Groups of four, RAMs left to the placer | 239,362 | 82,631 (35 %) | 234,612 | 74,590 (32 %) |
| Groups of four, sites fixed | 176,578 | 15,210 (9 %) | 156,553 | 14,193 (9 %) |

The second line of the first table is the warning: left alone, the placer put a group's four RAMs 51 tiles
apart in the middle case, and the path from RAM to register then had a choice and a long
wire in it. Its third line is the other one: the fixed RAMs took every site near the logic,
the UART's FIFO landed at the far side of the chip, and its word came too late. The hook
with the old per-RAM registers was not tried.

The last three lines are about the seventeen small RAMs that the placer places itself (FIFOs,
the vertex buffer, line buffers). Each has a register to reach in the clock its word comes
out, so each has to stand near its own logic, and they compete for the free sites there.
Fixing one of them (the UART's FIFO, which had failed in one seed) took sites from the
others and moved the failure to the blender's FIFO in six seeds. More free sites at the end
helped the typical seed and not the worst. Free sites all along the rows, so that every
small RAM finds one near its logic, is what gave 16 of 16, with the slowest seed at 86.34 MHz.


## Running place and route

- Synthesis takes 30 s. Placing takes about 2.5 minutes. Routing is what varies.
- Every placement has a time limit (`SEED_MINUTES`, 15 by default), and a seed without a
  result counts as a failure. Before that, one router that did not converge held a whole
  round for 55 minutes.
- At most 16 placements at once on a 30 GB machine (about 1 GB each). 32 beside synthesis
  and the tests got all of them killed.
- Compare variants side by side: `make seeds BUILD=build/b` builds into another directory;
  `make -o build/top_ulx3s.json seeds` reuses a netlist.
- A round of 16 seeds through `make seeds` now takes 3.5 minutes.

## Measuring congestion

nextpnr runs a Python file before routing (`--pre-route file.py`). In it `ctx.cells` gives
each cell's type and, through `ctx.getBelLocation(cell.bel)`, its place; `ctx.nets` gives
each net's driver and users. Write them to a file and end with `os._exit(0)` to skip the
routing. Then, for every net, half the perimeter of the box around its cells is an estimate
of its wire; summed by signal name with the indices taken off, the first lines of the list
name what fills the chip. Things that cost time to find out:

- The hook does not run with `--no-route`.
- A hook that ends with `os._exit` loses what it printed to a file or a pipe, unless it
  flushes first (`sys.stdout.flush()`).
- `--pre-place` runs after packing: the cells have their final names, and
  `cell.setAttr("BEL", name)` there fixes a cell to a site. `ctx.getBels()` with
  `ctx.getBelType(bel)` lists the sites.

## Tried, did not work

- **nextpnr's "Estimated post-place max frequency"** does not predict the routed result:
  correlation 0.07 over 15 seeds, and about 20 MHz low. It cannot stop a bad seed early.
- **`--router router2`** finished 1 of 4 trial seeds (that one in 26 s where Router1 took
  94 s, same speed) and did not converge on the other three. Tried on the congested design
  only.
- **`--placer-heap-beta` 0.75 and 0.60**: the same placement and the same MHz for every
  seed as the default.
- **A FIFO in LUT RAM where `pop` comes from much logic.** LUT RAM is read without a clock,
  the read address depends on `pop`, and the whole `ready` chain in front of the FIFO ends
  up in the path. The blender's waiting FIFO in LUTs: 13 of 16 seeds down to 2 of 16. The
  engine's pixel FIFO, where `pop` is short, is in LUTs and is fine.
- **The blender's reads held off by a registered busy flag**: 13 of 16 down to 11.
