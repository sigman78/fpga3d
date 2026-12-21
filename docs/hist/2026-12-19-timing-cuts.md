# Six cuts: from "four placements of eight" to all eight

*2026-12-19 · first step of the simplification round · follows [promises](2026-12-19-promises.md)*

The place-and-route tool starts from a random placement, and the speed it reaches depends on
that start. The board's bitstream was built with one seed that met the clock. With eight
seeds, the design after the last step met 83.33 MHz on four, between 82.1 and 87.1 MHz: a
design whose timing is a coin toss, and the reason the alpha blend is parked. This step
makes six cuts in paths that were too long. After them all eight seeds meet the clock,
between 88.9 and 91.4 MHz.

## The decisions

The user's: *"Go with simplification round"*. The review had put the timing cuts first in
that round, "eight seeds after each, with a rule set beforehand for what counts as met".

Mine, said before the first cut so that I could not move it later:

- **Target: 7 of 8 seeds at 83.33 MHz.**
- **Five cuts, in a given order; if that is not enough, stop** and report, with 71.4 MHz as
  the way out for the user to decide. No open-ended tuning.

What I did with my own rule is below, under "what went wrong": I changed the fifth cut on
the strength of two tables, the tables then pointed back at the one I had dropped, and I made
it as a sixth.

## The tool first

`nextpnr` reports one path per clock: the slowest. `scripts/seed_table.py` reads that out of
each seed's log (speed, from, to, how many logic elements, how the time divides into logic
and routing), and `make seeds` places eight seeds side by side and prints the table. Every
table below is its output.

## The baseline

```
seed     MHz       from                              to                               el  logic + routing
   1   82.81  FAIL u_sdram.ref_cnt                   u_sdram.sdram_dq_out.CE           8  2.43 + 9.64 ns (80% routing)
   2   83.10  FAIL u_scanout.u_fetch.busy            u_arbiter.tags.WRE               11  3.44 + 8.59 ns (71% routing)
   3   83.82  ok   u_rasteriser.u_cache.tag_q[0]     u_rasteriser.u_cache.req_valid.CE 10  2.90 + 9.02 ns (76% routing)
   4   82.11  FAIL u_rasteriser.u_engine.width       u_rasteriser.u_engine.dst_turns  23  4.15 + 8.03 ns (66% routing)
   5   85.27  ok   u_rasteriser.u_engine.tex_32[0]   u_rasteriser.u_engine.tex_33[0]  11  3.48 + 8.25 ns (70% routing)
   6   82.46  FAIL u_scanout.u_fetch.to_ask          u_rasteriser.u_pipe.spare_data.CE 9  2.58 + 9.55 ns (79% routing)
   7   87.05  ok   u_rasteriser.u_engine.dst_h       u_rasteriser.u_engine.dst_turns  11  3.54 + 7.95 ns (69% routing)
   8   84.08  ok   u_rasteriser.u_engine.dst_h       u_rasteriser.u_engine.dst_turns  15  3.68 + 8.21 ns (69% routing)
4 of 8 seeds meet 83.33 MHz; 82.11 to 87.05 MHz
```

Two things to read from it. Seven of eight paths are 66 to 80% routing: wire, not logic. A
path is long here because one signal has to reach many flip-flops spread over the chip, and
few of them are long sums. And the paths are five different ones in eight seeds: there is no
one culprit.

## The cuts

**1. The surface's logarithm, in two clocks** (`rast_regs.sv`). My own, from the first fix of
the review: the shorter of a surface's two sides, then its logarithm rounded up, in one
clock: a comparison, a choice, ten more comparisons. Worst on three seeds. The value is
needed eight clocks or more after the register is written, so it now takes two.

**2. "A refresh is due" as a flip-flop** (`sdram_ctrl.sv`). It was a comparison of a
10-bit counter, in front of the controller's "ready", which every user of the memory waits
for. Now a flip-flop that is set in the clock the counter gets there. The proof has one line
more: the flip-flop is always what the comparison would say.

**3. The cache's fetch starts from the miss a clock ago** (`rast_cache.sv`). The miss comes
late in its clock: tags out of the memory's register, compared, the first missing block
chosen. Starting the fetch in that clock put all it sets (about 90 flip-flops) behind that.
The cache already had the miss as a flip-flop, `lk_miss`, for its user; the fetch now starts
from it, with the block that was wanted kept beside it. `busy` is "not idle, or `lk_miss`",
so the user sees it rise in the same clock as before. Cost: a clock per fetch, 78 for 77.

**4. The display fetch's request as a flip-flop** (`fb_fetch.sv`). It was "busy, and reads
left to ask for": a count compared with 0, at the start of the arbiter's choice. Now set at a
line's start and cleared with the last read. In simulation the two are compared in every
clock.

**5. The arbiter's note for every request** (`mem_arbiter.sv`). The arbiter notes which port
each read came from, in a small memory, to send the answer back. The memory was written "if a
request is taken and it is a read", and "is it a read" is the chosen port's flag: so the
write enable waited for the choice among five ports and then for that port's flag. Now the
port is noted for every request taken, and the note is kept (the write position moves on)
only for a read. A write's note sits in a place that is not in use, and the next request
writes over it.

**6. The controller's pins loaded in every clock** (`sdram_ctrl.sv`). While a row is open,
the controller decides in each clock whether there is a READ or WRITE: is the request for
this row (15 bits compared), is nothing in the way. With the decision it loaded 13 address
and 16 data flip-flops at the pins. Now those are loaded in every clock of that state with
what a command would need, and only the command itself waits for the decision. With no
command the memory does not look at the address. One bit needed thought: A10 is low for a
READ or WRITE and high for the PRECHARGE that closes a row. It is now "nothing pending, and a
refresh is due or the request is for another row": in those cases the command, if any, is a
PRECHARGE, and in all others it is not. The 12 proofs of the controller hold as they were.

## The tables, in the order they came

| After | Seeds that meet | MHz | Worst paths |
| --- | --- | --- | --- |
| item 7 (baseline) | 4 of 8 | 82.1 to 87.1 | logarithm ×3, display fetch ×2, cache, refresh, trilinear filter |
| cut 1 | 4 of 8 | 79.6 to 87.7 | display fetch ×5, cache ×2, self-test → arbiter |
| cut 2 | 6 of 8 | 79.5 to 87.9 | → arbiter's note ×4 (display fetch, self-test), cache ×2, trilinear filter ×2 |
| cuts 3, 4 | 5 of 8 | 76.0 to 87.7 | controller's decision → pins ×5, trilinear filter ×2, shading sum |
| cut 5 | 7 of 8 | 76.1 to 95.2 | controller's decision ×4 (one fails, at 76.1), trilinear filter ×2, perspective setting ×2 |
| cut 6 | **8 of 8** | **88.9 to 91.4** | trilinear filter ×5, controller's decision → pipe ×2, shading sum |

Cuts 3 and 4 share a run: I synthesised them together to save one.

## What went wrong

- **A cut can make the count worse.** After cut 1 the number of seeds was the same and the
  slowest was slower; after cuts 3 and 4 one seed fewer met the clock than before them, and
  two fell to 76 MHz. Each cut did remove its path (none of them comes back in a later
  table), and each time another one, 5% slower in this placement, was behind it. With one
  path reported per seed, a table says what the worst is and nothing of how many are close.
- **I changed my own list, and was wrong.** The fifth cut on my list was the controller's
  decision ("same row as the request before", worked out earlier). After cut 2 that family
  had not been worst in any seed, and the arbiter's note was worst in four; so I wrote the
  arbiter's cut in its place and said so. The next table, of cuts 3 and 4, had the
  controller's decision worst on five seeds. The data I had gone by was one path per seed of
  a design two cuts back.
- **So there are six.** The target was met after the five (7 of 8). The one seed that failed
  did so at 76.1 MHz in the controller's decision, the cut was written and proven by then,
  and before its run I set what would keep it: 7 of 8 or better, and a slowest seed better
  than 76.1. It gave 8 of 8 and 88.9. It is also a simpler cut than the one on the list: it
  moves nothing before the pipe and adds nothing to the proof.
- **A test file's name guessed wrong** (`test_sdram.py` for `test_sdram_ctrl.py`): "no
  tests ran", which is easy to read as "no failures".

## What it costs

- A clock per cache fetch (78 for 77). Nothing else changes in what the design does or
  when: the same pixels, the same accesses to the memory in the same clocks.
- The SDRAM's address pins now move in clocks without a command, following the next
  request's column. More switching on 13 pins; the memory ignores it.
- Cells: 25,704 for 25,435; flip-flops 12,486 for 12,455 (pre-pack).

## Checks

- Twelve deliberate faults in the new logic, each in its own copy: all caught. Five by the
  controller's proofs (the flip-flop set a clock late, or not cleared; A10 always low, or
  not looking at "pending"; the wrong column), two by the arbiter's (a write's note kept; no
  note for a read), two by the new check in the display fetch, two by the cache's test, one
  by the rasteriser's (the logarithm of the longer side).
- `make check`: 89 tests, 45 proofs.
- Bitstream with seed 7: 89.15 MHz. On the board: `hostlink.py test`, the self-test of all
  32 MB (0.42 s a pass, as before), `memtest`, `gfx.py check`, `raster.py check --rounds 8`
  with seeds 1 to 3 and `--screen --rounds 3`: all ok; `STATUS` 0 after them. The demo: 300
  frames at 59.5 a second, 1.74 ms of drawing a frame.

## What is not done

- **The trilinear filter** (stage 33, family C of the review) is now the
  slowest path on five of eight seeds, at 88.9 to 91.4 MHz. The review has a cut for it
  (keep own × (16 − f) from the first visit).
- "Same row as the request before" worked out before the pipe (the review's A2): the
  controller's decision still starts with a 15-bit comparison, and is second slowest.
- The margin is 6.7% on the slowest seed. The alpha blend that was parked for timing has not
  been tried on this.

## Angles for a write-up

- Eight seeds and one path each: what a table of worst paths can and cannot say.
- Routing, not logic: 70 to 80% of every slow path is wire, and the cure is fan-out (who
  waits for this signal), not arithmetic.
- "Load the pins anyway": a decision that gates 29 flip-flops, against one that gates a
  command.
- A flip-flop that says what a comparison would, and the one line in the proof that keeps
  them the same.
- A rule set beforehand, bent once, and what the next table said about that.
- The count got worse twice on the way to 8 of 8.
