# A faster loop: plan

*2026-12-20. Steps 1 and 2 and the first item of step 3 are done; the rest is in order of what it should give.*

The loop is: change a module, `make check`, and for anything that touches timing `make seeds`.
Measured on this machine (32 cores) at commit d36536a:

| Step | Time | What it is made of |
| --- | --- | --- |
| `make check`, everything | 10 min 45 s | proofs 7 min 49 s, tests 2 min 52 s, lint and the video simulator a few seconds |
| the proofs | 7 min 49 s | `rast_recip` prove alone (4 min 48 s to 7 min 49 s between runs); `uart_loopback` 3 min, `sdram_ctrl` 6 min, the other eleven files under 20 s together |
| the tests | 2 min 52 s | the whole-system test `test_core` 2 min 46 s (one case, `framebuffer_on_screen`, 87 s); the three rasteriser builds 54 to 71 s each, side by side; the other 20 test files under 10 s each |
| `make seeds` | 3 min 9 s | synthesis 18 s, then eight placements side by side, each about 2.5 min (placement 80 to 90 s, routing 40 to 120 s) |

Two findings about seeds, from the 63 placements kept in `build/seeds_*`:

- **A seed has no quality of its own.** A seed's distance from its sweep's mean changes sign
  from one sweep to the next (seed 8: from -12.3 to +2.5 MHz; seed 4: -5.1 to +7.5). Any change
  to the netlist deals the cards again: the promises step changed 32 cells of mapping and no
  logic, and went from 8 of 8 seeds to 4 of 8.
- **Nothing cheap predicts the result.** The estimate after placement agrees with the final
  speed only loosely (correlation 0.58 within a sweep) and reads about 12 MHz low. Within one
  sweep the speeds spread by 0.7 to 6 MHz (standard deviation), so of two versions of the
  design, the mean of eight seeds tells apart only what differs by 2 MHz or more.

So the way forward is not to guess the seed but to run less, and to read more out of each run.

## 1. Run only what a change can have broken (done)

- **Proofs.** A job that passes leaves `build/formal/<name>.ok`; make runs a job again only if
  its `.sby` file, a file in its `[files]` section or the toolchain's version file is newer.
  sby copies exactly the `[files]` into its work directory, so that list cannot be short.
- **Tests.** `sim/cocotb/conftest.py` writes down, for each test file that passed whole, a
  checksum of everything it read: itself, the Python files of the repository it imports (by
  its import statements, through others too), and the sources Verilator read for its builds
  (Verilator's own list). A test file is left out while all of them are as they were.
- `make check FRESH=1` (or `make test FRESH=1`, `make formal FRESH=1`, `pytest --fresh`) runs
  everything. **Rule: once before a merge and before a bitstream goes to the board.**

| Change | Before | Now |
| --- | --- | --- |
| nothing | 10 min 45 s | 2 s |
| `rtl/rast/rast_engine.sv` | 10 min 45 s | 3 min 0 s (rasteriser and whole-system tests; no proof reads it) |
| `rtl/common/fifo_sync.sv` | 10 min 45 s | 3 min 1 s (its own test and proof, and the three test files of what contains it) |

What it cannot see is listed at the top of `conftest.py`: files opened by a name worked out
at run time, settings from the environment, and the worth of fresh random numbers.

## 2. Read the design out of a sweep, not one path per seed (done)

`make seeds` now has nextpnr write a timing report per seed, and `scripts/seed_table.py`
prints a second table from them: the registers where the slow paths end, over all seeds. For
each, in how many placements it is among the 20 slowest, and the speed its longest path allows
in the worst, the middle and the best placement.

- Slow in 8 of 8 with a narrow range: the design. A change to the logic is what helps.
- Slow in 1 or 2 with a wide range: the placement. Another seed does it; leave the logic alone.
- The last line names the register no seed got past, and the speed: the ceiling for seeds.

First run (d36536a): 8 of 8 seeds, 88.8 to 96.4 MHz, middle 93.7. Five registers are slow in
every placement: stages 31 to 33 of the pixel pipeline (`tex_32`, `tex_33`, `lower_31`) and the
depth buffer's read (`bank_q`, `rd_data`). `tex_32` is the ceiling: 100.2 MHz in its best
placement. The worst paths of seeds 3, 4, 5 (host FIFO to `in_data`) are slow in 6 of 8 with
a range of 91.7 to 110.8: mostly placement.

The summary line also gives the middle and the mean of the eight speeds now; compare those
between two versions, not the count of seeds that pass nor the best seed.

## 3. Shorten the three long proofs

They are 95% of the proofs' time and belong to modules that rarely change, so step 1 hides
them most days; a `FRESH=1` run still pays for them.

- `rast_recip` prove (4 min 53 s; it is the whole of the proofs' time now): the 16-stage reciprocal. Try other engines (`abc pdr`,
  `smtbmc bitwuzla`), or prove one stage's step and the composition apart.
- Done: `sdram_ctrl`'s twelve tasks side by side, 6 min 9 s -> 2 min 9 s; all proofs fresh
  7 min 49 s -> 4 min 53 s. sby does run a file's tasks side by side by itself; it stopped
  doing so in step 1, when the proofs became targets of a second make: sby found make's
  `MAKEFLAGS` in its environment, took itself for a member of make's job pool, could not
  reach the pool from a plain recipe line and fell back to one task at a time. It is now
  started without `MAKEFLAGS`. So the 7 min 49 s and the 10 min 45 s in the tables above
  were partly of step 1's own making; a full fresh check is now about 7 min 50 s
  (tests 2 min 52 s, then proofs 4 min 53 s).
- Tests and proofs run one after the other in `make check`. Side by side the full check
  would be the proofs' 4 min 53 s.
- `uart_loopback` bmc (3 min) and the `sdram_ctrl` bmc runs (1 to 2 min each): try a second
  solver side by side, and see whether the depth is more than the property needs.

## 4. Shorten the two long tests

After step 1 a rasteriser change waits 3 min, and all of it is `test_core` (2 min 46 s); the
rasteriser builds are done in 71 s beside it. Measured from cocotb's result files and one run
under its profiler (`COCOTB_ENABLE_PROFILING=1`):

- **`test_core`**: 255 ms of simulated time, 21 million clocks, at 128 thousand clocks a
  second: no Python in every clock, so mostly Verilator's own speed on the whole design (not
  profiled yet). Its nine cases run one after another in one process. As nine pytest tests on
  one build they would run side by side, and the wait would be the longest case, 87 s; that
  one shows whole frames and is the next to look at (fewer or smaller frames).
- **`test_rasteriser`**: 35 to 50 thousand clocks a second, and more than half of it is
  Python: of 71 s about 40 s Python and 30 s Verilator. The memory stand-in runs once per
  clock (2.6 million times) and looks up 14 signals by name each time (36 million lookups),
  then reads them as text. Keeping the handles in variables, and reading the few signals of a
  quiet clock first, should take a good part of the 40 s; moving the stand-in memory into
  SystemVerilog (as `sim/models/sdram_model.sv` is) would take nearly all of it.

## 5. Know before placement

- Logic depth after synthesis does not depend on the seed and takes seconds (`ltp` in yosys,
  or `sta`). On the paths the design owns, logic is a third to a half of the time. A table of
  the deepest paths per module after `make synth` says whether a cut worked before any
  placement is run.
- Placing one module by itself answers "is this logic too deep" in well under a minute, not
  "does it fit in the whole design" (the block RAMs' columns and the crowding are missing).

## 6. Margin, and no seed hunting

- With the worst of eight seeds some 5% above the clock, one fixed seed is enough and the
  sweep is a check made now and then. At d36536a the worst seed is 6.6% above.
- `--router router2`: tried once (seed 7, same placement): routing 20 s for 49 s, but 80.1 MHz
  for 96.4. Not for builds; perhaps as a quick look, to be tried on a whole sweep first.
- Not tried: `--parallel-refine` (placement refinement on several cores), and asking nextpnr
  for a higher frequency than needed so that every seed has margin.
