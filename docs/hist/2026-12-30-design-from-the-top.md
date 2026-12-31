# The design document begins with what it is for

*2026-12-30. Asked for by the user: archive the parts of the documents that are no longer relevant, and let `design.md` start with goals, approach, building blocks, the triangle rasteriser, the API and the limits, with the
details in documents of their own.*

## What was wrong

`design.md` was the document to start with, and it started with a diagram of every block and clock in the FPGA. It said how the thing is built and never what it is meant to be: that was in `plan.md`, under "Scope" and
"Principles", next to the open work. The word for the kind of renderer this is, immediate mode, was nowhere.

## What there is now

- **`design.md`** is new and short: goals, approach, one small diagram of the building blocks, a frame's way through them, what follows from drawing triangles at once and in order, the three levels of the API, the limits with
  the reason for each, and what was decided against. Scope and principles came from `plan.md`.
- **`gateware.md`** is the old `design.md` without the rasteriser: blocks, clocks and crossings, the SDRAM's users, the 2D unit, tests and proofs.
- **`rasteriser.md`** is the old document's part on triangles, pixels and the inside of the engine.
- **`plan.md`** has only what is open.

## Parts that went to the archive

| Part | Was in | Now in |
| --- | --- | --- |
| The table of finished phases | `plan.md` | [README.md](README.md#the-phases-in-short) of the history |
| Names of removed things (the choice of terms stays in the glossary) | `glossary.md` | [../archive/README.md](../archive/README.md#old-names) |
| How other machines take commands; possible directions for the register bus | `command-stream.md` | [../archive/register-bus-notes.md](../archive/register-bus-notes.md) |
| The table of how far meshes share vertices | `performance.md` | was already in [../archive/draw-calls.md](../archive/draw-calls.md); one sentence stays |
| The list of what is done, in prose, and the dates of when each item reached the board | `gpu-spec.md` | gone: the tables say it, and the dates are in this history |

No document was out of date as a whole. Left as they are, on purpose: the specification's fixed and dropped items (its own rule: a reference is for good), the rough edges in `command-stream.md` (the specification cites them
by number), what did not work in `timing-notes.md` (it saves the next one the attempt), and `worklog.md`.

## The fill rate, measured again

The full-screen numbers were ten days old, from before the depth test moved in front of the texture. They are now a script, `scripts/bench_fill.py`, and unchanged: 1.11 clocks a pixel opaque or textured, 2.59 blended. New
are trilinear (2.06) and hidden pixels (1.03).
