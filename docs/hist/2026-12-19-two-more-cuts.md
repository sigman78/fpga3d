# Two more cuts: the trilinear mix, and "same row" said a stage earlier

*2026-12-19 · follows [1,759 flip-flops](2026-12-19-fewer-flip-flops.md) and [six cuts](2026-12-19-timing-cuts.md)*

After the simplification round the slowest path on five of eight placements was the mix of a
texture's two levels (stage 33, trilinear filtering). This step cuts it, and then the path
that was behind it: the SDRAM controller's comparison "is this request for the row I have
open". Eight placements were at 84.9 to 91.7 MHz; they are now at 88.8 to 96.4.

## The decisions

The user's: *"merge then and continue with stage-33 optimization"*, after asking what stage
33 does.

Mine: to go on to the controller's comparison when the first cut's table had one seed below
the clock in that path (below). It was the one cut left from the plan's list for the round,
where I had made another one in its place.

## The mix, split over the pixel's two visits

With trilinear filtering a pixel goes through the pipeline twice, a clock apart: first with
its own level's texels, then with the next level's. Stage 33 kept the first colour and, on
the second visit, worked out

```
(16 × own + (next − own) × f) / 16        f: sixteenths of the way to the next level
```

a subtraction, a multiplication by four bits and an addition, for red, green and blue, in one
clock. The same value is `own × (16 − f) + next × f`, and its first half is known on the
first visit. So the first visit now keeps `own × (16 − f)` (12 bits where it kept 8), and
the second adds `next × f`:

```systemverilog
if (sv[MIX] && sh[MIX]) own_33[part] <= rest(tex_32[part], fl[MIX]);
tex_33[part] <= two ? with_rest(own_33[part], tex_32[part], fl[MIX]) : tex_32[part];
```

Each visit has a multiplication and one addition. It rests on the pixel having the same `f`
both times, which the division gives it; a check in simulation says so in every clock, since
the first half now takes `f` from one visit and the second from the other.

Result: the mix was the slowest path on five seeds at 88 to 91 MHz; after the cut on two,
at 92.7 and 96.3. But:

```
   1   82.49  FAIL u_sdram.req_addr      u_sdram.req_wdata.CE     8  2.45 + 9.67 ns (80% routing)
   ...
7 of 8 seeds meet 83.33 MHz; 82.49 to 97.68 MHz
```

One seed fell below the clock in a path this cut does not touch, and the same path was the
slowest on three more.

## "Same row", said with the request

That path: the request's address at the controller, compared with the row the controller
has open (15 bits), gives "hit"; with it "ready"; and "ready" goes back to the register
stage in front of the controller and decides whether its 41 flip-flops take the next
request. 80% of it is wire.

The comparison can be made earlier, because of something that is always true: **the row the
controller has open is the row of the request it took last.** That request either opened
the row or was for it. So "for the open row" is "for the same row as the request before",
and that can be said by whoever sends the requests, a clock earlier.

- `rtl/mem/mem_same_row.sv` (new, ten lines): keeps the row of the request taken last, and
  compares the next one's with it. It sits where requests enter the register stage, and its
  answer goes through the stage with the request, as one bit more.
- The controller has an input `req_same` and uses it for "hit". Its own comparison is gone.
- That the bit is true is a rule for the controller's user, so it is a promise (the module of
  the step before last): assumed in the controller's 12 proofs, checked in every simulation.
  The proofs have one line more, the invariant above: with a row open, the last request's row
  is the open row's.

After the bit, "ready" starts from flip-flops: the bit, the state, three small counters.

## Checks

- The controller's proofs fail when the promise assumes nothing, and when "hit" is the bit
  turned round: the proof needs the rule and uses it.
- Four faults in how the bit is made (always yes; always no; the row noted when a request is
  offered and not when it is taken; the bit a clock behind its request): each stops the
  simulation in `same_row_said_right`.
- Four faults in the mix (the first colour kept whole; the second share not added; each
  share with the next pixel's fraction): each fails the comparison with the model. A fifth
  passed and was no fault: "the fraction of the pixel one stage behind" is, for a first
  visit, the same pixel's second visit and the same fraction.
- `make check`: 89 tests, 49 proofs.
- Timing, eight seeds: after the mix 7 of 8 (82.5 to 97.7 MHz); after both 8 of 8 (88.8 to
  96.4). The controller is the slowest path on no seed now. Three seeds end at the host
  FIFO's block RAM (6.3 ns from clock to data before any wire: a floor), one each at the
  mix (92.2 MHz), the shading sum, the perspective setting, the arbiter's count of notes,
  and a register write into the fog table.
- Bitstream with seed 7: 96.41 MHz. On the board: link test, the self-test of 32 MB (0.42 s
  a pass), `memtest`, `gfx.py check`, `raster.py check --rounds 8` with seeds 1 to 3 and
  `--screen --rounds 3`: all ok, `STATUS` 0. The demo (trilinear on, as it is by default):
  300 frames at 59.6 a second, 1.74 ms of drawing a frame.

## What went wrong

- **`before` is a reserved word** in SystemVerilog (it belongs to constraints for random
  tests). The proof tool had read the controller without the new module and passed; the
  lint, which reads everything, refused the name.
- **My own rule for the first cut said "8 of 8 or take it out"**, set before its run, and
  the run gave 7. I kept the cut: its own path was 2 to 5 MHz faster, the failing seed failed
  elsewhere, and the cure for that was on the plan. I say it here because a rule that is
  dropped when it bites is not worth much; the honest form of it would have been "its own
  path no longer the slowest, and nothing else made worse by it", which a table of one path
  a seed cannot show.

## What is not done

- The alpha blend, parked for timing, has not been tried on this.
- The next slowest paths are in the tables: the shading sum into stage 34, the host FIFO's
  block RAM into the bridge (a floor), the perspective setting into the division's first
  stage.

## Angles for a write-up

- A mix of two things that arrive a clock apart: do the first one's half when it arrives.
- "The open row is the row of the last request": an invariant that moves a comparison out
  of the place where it hurts.
- A rule for the user as one line: assumed in twelve proofs, checked in every simulation,
  and four ways to make the bit wrong all end in the same named check.
- One seed in eight, and the question whether the last cut broke something or uncovered it.
