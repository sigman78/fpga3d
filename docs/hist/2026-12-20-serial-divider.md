# Edge setup in the FPGA, step 2: a divider that takes a clock for each bit

*2026-12-20 · a new module, not used by anything yet · `rtl/common/div_serial.sv`*

The second of five steps of `docs/edge-setup.md`. The edge setup of a triangle needs
six divisions; this is the part that does one. Quotient and remainder of two numbers that are
not negative, one bit of the quotient a clock: 17 clocks for an edge's division.

## The decision

The user's: "merge it and go with step 2 - serial divider". The design document had set the
kind: slow and small, because a triangle's setup has thousands of clocks to spare and the
pixels' path has none. Mine, on the way:

- **The widths are the quotient's and the divisor's**, and the dividend has both together.
  The condition "the dividend is below divisor * 2^QW" then says two things at once: the
  quotient fits, and the register that becomes the remainder starts below the divisor.
- **What the proof says at full size.** A solver is slow at multiplying, so "quotient times
  divisor plus remainder is the dividend" cannot be asked at 33 by 16 bits (tried: no end
  in four minutes). The proof keeps a sum beside the quotient instead, doubled every clock
  and the divisor added where the quotient gets a 1, which is the product built up the
  way it is on paper. At full size it proves: the remainder is below the divisor, and the
  dividend is the remainder plus that sum. At small sizes, with a real multiplication, it
  proves besides that the sum is the product.

## How it works

Long division as on paper, in binary, where "how often does it fit" is "once or not at all".

    {remainder, quotient} = dividend                      at `start`
    every clock, QW times:
        moved = {remainder, top bit of quotient}          one bit to the left
        if the divisor fits into moved:  remainder = moved - divisor,  a 1 into quotient
        else:                            remainder = moved,            a 0 into quotient

The dividend's bits move up through the remainder one by one; the quotient's bits come into
the places they leave. One subtraction of DW + 2 bits a clock, whose borrow says "fits".

    clock      |  0    |  1 .. QW  |  QW + 1
    start      | high  |           |
    busy       |       |   high    |
    done       |       |           |   high      and the result stays until the next start

Two rules for its user, as `promise` lines: no `start` while busy, and the dividend below
divisor * 2^QW.

Size, synthesised alone: 55 flip-flops and 57 lookup tables at 17 and 16 bits (the edges),
103 and 104 at 32 and 32 (the interpolants, later).

## What it is for, concretely

`rast_edge` asks whoever loads it for n < d and e < d, and says "it is the PC's to keep". In
the edge setup both will be remainders of a division by d. The proof's line `remainder < by`,
at the edge's size and for all time, is that promise kept by hardware.

The test has the two divisions of an edge as the edge setup will make them (numbers made
positive by adding dy * 65536), for 1,500 edges, against the model's `edge_words`: the same
five words.

## What was checked

- **Proof** (`formal/div_serial.sby`, 7 tasks, 7 seconds): at 17/16 and 32/32 bits for all
  time, the statement above and the timing (busy for QW clocks, then `done` for one); at
  4/3, 3/4, 1/6 and 8/6 bits also with the real multiplication; three situations reached
  (a quotient of all ones with the largest remainder, a quotient of 0, a division started
  in the clock another is done).
- **Simulation** (`sim/cocotb/test_div_serial.py`), at both sizes: 3,000 divisions each
  against Python's own, the ends of every range among them, one in three started in the
  clock the one before is done, the result seen to stay; the edges' divisions; a reset in
  the middle of a division.
- **Eleven deliberate faults**, one at a time: each stopped by the proof and by the
  simulation.
- `make check`: lint clean (46 modules, each with and without the proof's code), tests and
  15 proof files pass.

## What went wrong

- **The proof's "can this happen" checks were satisfied by nothing.** The three situations
  were all "reached" in step 1, the clock after the reset, where no division can have
  ended. In the first clock the registers hold anything, and anything included "done, with
  a quotient of all ones". They are behind the same guard as the assertions now (after
  the reset), and are reached in steps 7 and 12, where a division can have ended.
- **One fault got past the proof at full size**: the quotient's bit the wrong way round
  (a 0 where the divisor fits). At full size nothing tied the quotient register to the sum
  beside it; only the small sizes, which multiply, saw it. One line more: the bit that
  comes into the quotient is 1 exactly in the clocks in which the divisor is added. With
  it the fault fails at every size.
- My test's own "largest dividend there is" was larger than the module allows; its own
  check of its numbers said so.

## What is not built

Nothing uses the divider: the design on the board is as it was. Next is the edge setup module
(`rast_edge_setup`): the sums of `docs/edge-setup.md` in order, with this and one multiplier.

## Angles for a write-up

- A proof that cannot multiply: prove the sum built up bit by bit at full size, and that
  the sum is a product at sizes where the solver can.
- "Reached in step 1": a reachability check that the unreset first clock satisfies, and
  how the step number gave it away.
- A fault the proof missed, and the one line it was missing.
- A promise from one module ("n below d") discharged by a proof in another.
