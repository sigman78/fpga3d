# Timing and placement

How the design is made to meet its clock: how to find what to fix, what worked, what did not. ULX3S 85F (LFE5U-85F, speed 6), yosys with yosys-slang, nextpnr-ecp5, system clock 83.33 MHz.

| As of 2026-12-30 | |
|---|---|
| Size | 29,631 LUT4 as placed (35%), 19,347 of them logic, 19,463 flip-flops, 175 of 208 block RAMs, 45 of 156 multipliers ([performance.md](performance.md)) |
| Default seed (`SEED` in the Makefile) | 15: 93.0 MHz with the standard tools, 96.5 with `FAST=1` |
| 16 placements, standard tools | 15 meet the clock, 77.9 to 93.0 MHz, middle 89.7 |
| 16 placements, `FAST=1` | 14 meet the clock, 81.8 to 96.5 MHz, middle 90.8 |
| Slowest in the failures | the rasteriser's blending, the blitter's line buffer |

## How to find what to fix

1. **Run 16 seeds, not 8, and read the table of registers before the list of seeds.**
   `make seeds SEEDS="1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16"` ends with a table (`scripts/seed_table.py`): for each register, in how many placements it is among the 20 slowest, and what its
   longest path allows in the worst, the middle and the best placement.
   - Slow in most placements, in a narrow range: the design. Change the logic, starting at the top.
   - Slow in one or two, in a wide range: the placement. Leave the logic alone.
   - The last line names the register that no seed got past: the ceiling for seeds.
2. **Do not chase each failing seed's worst path.** It moves the failure and not the count. The table names the path that matters.
3. **Compare the middle and the mean of the speeds,** not the best seed or the count alone. The count moves by two or three with any change of the netlist, also one that has nothing to do with the slow paths.
4. **A seed has no quality of its own.** Any change to the netlist deals the cards again. Do not hunt for seeds: pick the default anew from the last sweep.
5. **Long or uneven routing times are a finding,** not bad luck: they were congestion ("Block RAM groups").
6. **A path can get slower without being touched,** when a condition gains one more input far away. Look at the enable of wide registers.

## What worked in the RTL

| Change | Where | What it gave |
|---|---|---|
| A register straight after a block RAM's output, and the RAM's address from a register | `rast_prim_assembly.sv` (vertex buffer) | 6 of 8 seeds to 13 of 16 (output), then 15 of 16 (address) |
| A register before a multiplier's operand that a mux chooses | `rast_prim_assembly.sv`, `mq` | the path left the slow ones |
| A copy of far control registers next to the stage that uses them, and the choice after the product | `rast_engine.sv`, `alpha_near`, `tex_alpha_out` | the alpha register's worst placement 81.4 to 88.2 MHz |
| A multiplication alone in its clock: product into a register, then sum and choice | `rast_engine.sv`, the colour's product | worst placement of the colour's product 82.5 MHz to no longer slow; 14 of 16 to 16 |
| A small memory written beside the register file, for a reader that chose among all the registers | `rast_regs.sv`, `attr_verts` | the path left the slow ones |
| What comes next worked out ahead into registers, where it is needed every sixth clock | `rast_attr_setup.sv`, `rd_next`, `next_at` | nine LUTs in a row, slowest in 5 of 16, gone |
| A reset of its own, a clock later, for a unit across the chip | `vgafpga_core.sv`, `rst_mem` | slowest in 7 of 16, gone; 11 of 16 to 15 with the row above |
| `c * (1 - w) + F * w` for `c + (F - c) * w`: no difference first, so product and sum have a clock each (three multipliers more) | `rast_engine.sv`, `rast_fog.sv` | gone from 3 of 5 failing placements' slowest path; 12 to 14 of 16, `FAST=1` 15 to 16 |
| Data registers that load whenever there is room, not only on a valid word: a late `valid` reaches two flip-flops and not every bit's enable | `pipe_reg.sv`, with `REGISTER_READY` | the PC's way to the memory: middle 94 to 128 MHz, worst 88 to 121; 98 LUTs less |
| Choice among four block RAMs before the first register, the four placed side by side | `rast_depth.sv`, `rast_texram.sv`, `scripts/ram_floorplan.py` | middle 88.5 to 91.7 MHz; routing 4 times quicker and even |

Two facts about the ECP5's block RAM (`DP16KD`):

- Its output arrives 5.8 to 6.3 ns after the clock, half of the 12 ns period, before any wire. What follows in the same clock has to be short and near: a register, or one level of choice among neighbours.
- Registers on both sides cost latency. In a state machine, ask for words ahead of use, one after another, with a tag beside each read. Primitive assembly got shorter that way, not longer.

## Block RAM groups

The depth buffer is 75 block RAMs and the texture cache's words are 64. The chip has four rows of 52 RAM sites across its whole width (y = 22, 46, 70, 82), and the logic packs into one half. With a
register for each RAM and one wide choice after them, this read data was 35 to 43 % of all wire in the design.

The fix has two halves and **needs both**:

1. **RTL:** the first register takes the choice among a group's four RAMs (by two registered bits of the RAM's number), the second the choice among groups. A read takes three clocks.
2. **Placement:** `scripts/ram_floorplan.py`, run by nextpnr before placing (`--pre-place`), gives each group four sites side by side in a row. `make seeds` and the bitstream pass it. It finds the RAMs by
   name and stops the run if it finds none for one of the memories.

Measured on 2026-12-21 (middle MHz of 16):

| Variant | Meet 83.33 MHz | Middle | Router1 |
|---|---|---|---|
| A register for each RAM | 15, one never routed | 88.54 | 94 to 1,201 s |
| Groups of four, RAMs left to the placer | 0 | 76.22 | about 190 s |
| Fixed sites, every site at the logic's end taken | 0 | 74.78 | 58 to 82 s |
| 4 sites a row left free at the logic's end | 15 | 91.66 | 50 to 86 s |
| The same, the UART FIFO's two RAMs fixed in two of the free four | 10 | 87.56 | |
| 8 sites a row free at the logic's end | 14 | 93.12 | |
| **4 free at the end and one after every two groups along the row** | **16** | 91.56 | 54 to 69 s |

Left alone, the placer put a group's four RAMs 51 tiles apart in the middle case. The other RAMs (FIFOs, vertex buffer, line buffers) are the placer's: each has a register to reach in the clock its word
comes out, so each needs a free site near its own logic, and that logic is not all at one end. Fixing one of them only moves the failure to another. **A fixed placement takes room from what is not fixed.**

## Running place and route

- `make seeds` places the seeds of `SEEDS` (1 to 8 unless said) side by side; `make bit SEED=n` builds one. A placement counts as failed if **any** clock is too slow, the FT232H's too.
- Synthesis takes about 30 s, placing about 2.5 minutes (2026-12-21); routing is what varies.
- Every placement has a limit (`SEED_MINUTES`, 15), and no result counts as a failure. A router that does not converge would otherwise hold the whole round. For a verdict, `SEED_MINUTES=40`.
- About 1 GB of memory each: at most 16 at once on a 30 GB machine, with nothing else heavy beside them.
- Variants side by side: `make seeds BUILD=build/b`; `make -o build/top_ulx3s.json seeds` reuses a netlist.
- **`FAST=1`** takes yosys and nextpnr from https://github.com/sigman78/ecp5-fast-tools (`--router fast --parallel-refine`; the folder is `ECP5_FAST` in the Makefile). It is a choice, never the default.
  The same seed gives another placement than with the standard tools, so check all clocks again. `ecppack`, Verilator and `sby` stay the standard ones.
- `make loop` and `make bit` also check the FT232H pins' cells ([ft232h-link.md](ft232h-link.md), "Timing").

## Checking a change quickly

- `make check` runs lint, the video simulator, tests and proofs, and **leaves out what cannot have changed**: a proof whose `.sby` file, source files and toolchain are as they were when it passed
  (`build/formal/*.ok`), and a test file whose imports and Verilator sources are unchanged (`sim/cocotb/conftest.py` says what it cannot see).
- `make check FRESH=1` (or `test`, `formal`) runs everything. **Do that before a merge and before a bitstream goes to the board.**
- `make replay` draws general workloads (and with `PAK=` frames of the Quake 2 level) on the rasteriser's RTL behind the real host bridge: clocks, bytes and a digest of the pixels. No placing, no board;
  the way to compare two designs.
- Not tried: judging a cut by logic depth after synthesis (yosys `ltp`, seconds, no seed), or by placing one module alone (which says whether it is too deep, not whether it fits the whole design).

## Measuring congestion

nextpnr runs a Python file before routing (`--pre-route file.py`). `ctx.cells` gives each cell's type and, through `ctx.getBelLocation(cell.bel)`, its place; `ctx.nets` each net's driver and users.
Write them to a file and end with `os._exit(0)` to skip routing. Half the perimeter of the box around a net's cells estimates its wire; summed by signal name without indices, the top of the list
names what fills the chip.

- The hook does not run with `--no-route`.
- A hook that ends with `os._exit` loses what it printed unless it flushes first (`sys.stdout.flush()`).
- `--pre-place` runs after packing: cells have their final names, `cell.setAttr("BEL", name)` fixes one to a site, `ctx.getBels()` with `ctx.getBelType(bel)` lists the sites.
- Count wire in nets, not ends: buses that go to every RAM were not the problem, thousands of nets from one RAM to one far register were.
- Look at a dump of where the placer puts things **before** building an RTL change that relies on it.

## Tried, did not work

- **nextpnr's "Estimated post-place max frequency"** does not predict the routed result (correlation 0.07 over 15 seeds, 0.58 within another sweep; 12 to 20 MHz low). It cannot stop a bad seed early.
- **`--router router2`** (nextpnr's standard tools): on the congested design 1 of 4 seeds finished (in 26 s where Router1 took 94 s, same speed); on seed 7 before that, 20 s for 49 s but 80.1 MHz for 96.4.
- **`--placer-heap-beta` 0.75 and 0.60:** the same placement and MHz for every seed as the default.
- **A FIFO in LUT RAM where `pop` comes from much logic.** LUT RAM is read without a clock, so the whole `ready` chain ends up in the read path. The blender's waiting FIFO in LUTs: 13 of 16 down to 2.
  The engine's pixel FIFO, where `pop` is short, is in LUTs and is fine.
- **The blender's reads held off by a registered busy flag:** 13 of 16 down to 11.
- **The block RAM floorplans above** other than the last: groups without fixed sites, no free sites, a fixed site for one small FIFO, all free sites at one end.
- **The FT232H FIFO itself made 32 KB deep** (16 block RAMs) did not meet the clock; a separate `fifo_deep` behind a small two-clock FIFO does.
- **Fixing the worst path of each failing seed**, two rounds of it: 6 of 8 before and after.

## Where it came from

- [archive/speedup-loop.md](archive/speedup-loop.md): the faster check and the seed table.
- [hist/2026-12-21-timing-after-reciprocal.md](hist/2026-12-21-timing-after-reciprocal.md), [hist/2026-12-21-routing-congestion.md](hist/2026-12-21-routing-congestion.md): where most of the entries come from.
- [hist/2026-12-30-fog-in-two-products.md](hist/2026-12-30-fog-in-two-products.md), [hist/2026-12-30-start-screen.md](hist/2026-12-30-start-screen.md): the latest sweeps.
