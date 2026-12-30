# A faster loop: run what changed, read more from a sweep

*2026-12-20 · tooling · plan in [speedup-loop.md](../archive/speedup-loop.md)*

The user asked what the slowest part of the loop is, and whether the result of a placement
seed can be predicted or at least tested faster. The answer came from the logs already in
`build/`, then two changes to the tooling. No logic changed; the board was not touched.

## What the logs said

`make check` took 10 min 45 s: proofs 7 min 49 s (three of fourteen files are 95% of it),
tests 2 min 52 s. A sweep of eight seeds took 3 min 9 s.

The 63 placements kept from earlier sweeps answered the question about seeds. A seed's
distance from its sweep's mean changes sign from sweep to sweep (seed 8: -12.3 to +2.5 MHz),
so "the good seed" is the luck of one netlist. The estimate nextpnr prints after placement
agrees with the final speed only loosely (correlation 0.58 within a sweep, about 12 MHz low),
so stopping early to rank seeds would not work. The spread inside one sweep is 0.7 to 6 MHz.

## The decisions

The user's: write the plan, implement its first two steps.

Mine:

- **Proofs by make's own rule.** A stamp file per `.sby`, depending on the files in its
  `[files]` section. sby copies exactly those files into its work directory, so a job that
  runs at all has a complete list. The stamps also depend on the toolchain's version file.
- **Tests by checksum, not by time.** A test file's list of what it reads is taken from
  facts, not declared by hand: the import statements (followed through the repository's own
  files) and Verilator's dependency file in each build directory. Checksums, so that putting
  a file back as it was puts the passed state back too. The build directories are found by
  wrapping the runner's `build` for the length of a test; they travel in the test's report,
  because with pytest-xdist the tests run in other processes than the one that writes.
- **Left out, not skipped.** A skipped test prints a line each; 89 of them would bury the
  result. Left-out test files are named in one line at the end.
- **`FRESH=1` as the way back**, and a rule in the plan: a full run before a merge and before
  a bitstream goes to the board. What the checksums cannot see (names worked out at run time,
  the environment, fresh random numbers) is written at the top of `conftest.py`.
- **Endpoints, grouped by register.** nextpnr's `--detailed-timing-report` gives the longest
  path into every register. All bits of a register and all elements of an array count as
  one, by the source's name. A register is "slow" in a placement if among the 20 slowest; the
  table says in how many of the eight, with worst, middle and best speed.

## What went wrong on the way

- I looked for a running nextpnr with `pgrep nextpnr` and found none. The toolchain starts
  its programs through its own loader, so the process is named after the loader; another
  session's sweep was in fact running. `pgrep -f` finds it.
- The first full check ran past the ten minutes I had allowed: my figure of "about 5 min" came
  from old logs, and `rast_recip`'s proof took 7 min 49 s this time against 4 min 48 s before.
- The Makefile said sby runs the tasks inside a file side by side. The end times of
  `sdram_ctrl`'s four bmc runs (2:00, 3:53, 5:01, 6:08) say one after another. Comment
  corrected; splitting them is now the first item of step 3.
- A run of chosen tests (`-k`) at first deleted the file's passed record. Now it leaves the
  record alone unless a test fails.
- `--router router2`, tried once on the side: 20 s for 49 s of routing, 80.1 MHz for 96.4.

## Checked

- Nothing changed: `make check` 2 s, exit 0, all 24 test files and 14 proof files left out.
- A comment added to `rast_engine.sv`: 3 min 0 s; `test_rasteriser` and `test_core` ran (4
  tests), no proof. Comment removed: everything left out again.
- A fault planted in `fifo_sync.sv` (`in_ready` always 1): `make test` and `make formal` both
  fail (2 tests, the proof at `fifo_sync.sv:102`), nothing recorded. File restored: its own
  test and proof and the three test files of what contains it run and pass, 3 min 1 s.
- `make seeds` on d36536a: 8 of 8, 88.8 to 96.4 MHz, middle 93.7; five registers slow in every
  placement (pipeline stages 31 to 33, the depth buffer's read); `tex_32` the ceiling at
  100.2 MHz. Old log directories without reports still print the first table.

## Next

Steps 3 to 6 of the plan: `sdram_ctrl`'s tasks side by side, the reciprocal's proof, the
two long tests, logic depth after synthesis.

A correction made the same night: I had written that a rasteriser change now waits for the
rasteriser tests. The result files say it waits for `test_core` (2 min 46 s, nine cases in a
row in one process); the rasteriser builds take 54 to 71 s beside it, and a profile of one
shows more than half of that is the test's Python (a memory stand-in that runs every clock
and looks its signals up by name). Step 4 of the plan rewritten.

A second correction: the Makefile's old comment was right and my reading of the end times
was wrong about the cause. sby runs a file's tasks side by side; it had stopped because of
my own step 1. As a target of a second make, sby inherits `MAKEFLAGS`, sees a job pool
announced there, cannot reach it from a plain recipe line, and runs one task at a time.
Started without `MAKEFLAGS`: `sdram_ctrl` 6 min 9 s -> 2 min 9 s, all proofs 7 min 49 s ->
4 min 53 s. So part of the "before" figure of 10 min 45 s was the cost of my change, measured
before I knew; the old xargs line would have given about 7 min 50 s.
