# Attribute setup: the list of vertices in the model and the library

*2026-12-20 · stage 3, step 1 of 4 · Python only, no hardware · `sim/models/raster_model.py`,
`sw/host/raster.py`, `sim/cocotb/test_raster_model.py`*

## The decision

The user's "Proceed with stage 3 when done" stands; the design (`docs/attribute-setup.md`)
left four choices to the user, each with a recommendation, and no answer had come when this
step was built. It follows the recommendations: exact for the vertex attributes as sent;
colour as 8 bits a part in two words a vertex; all attributes at once; the LOD base stays
the PC's. All four are still the user's to change. What a change would cost is in the design
document.

Decided in building (mine, to be looked at in the walk through):

- **No new places in the list.** An attribute's per-vertex words sit where its six words
  will be (depth 19..21 of 19..24, colour 25..30 of 25..42, S 43..48, T 49..54, Q 55..60),
  and the six words take their place. The list stays 62 long; the hardware would otherwise
  need 27 more words of flip-flops. The price: all vertex attributes are read before any
  word is written (colour's six words lie under red's six).
- **Attribute by attribute, not vertex by vertex.** As the design had it. Stage 4 wants
  vertex by vertex on the line; that is the count's order and moves no place.
- **Bit 12 does nothing without bit 11.**
- **The start as `va + round(along / area)`**, not `round((va * area + along) / area)`: the
  same number, a dividend 32 bits shorter.

## How it works

`attr_setup_words(verts, head, values, half)` in the model: area, across, down from the
vertex positions and the three per-vertex values; three divisions by the area, each to the
nearest; the low 32 bits of each result. `vertex_attrs` unpacks the list (depth and colour
shifted up to 16.16, S and T signed, Q not). `next_place` is the list's count, now a
function. The model keeps bit 12 only when made with `attr_setup=True`, so that the
hardware's tests, which compare the mode register, are not disturbed. The library:
`triangle_words(..., attr_setup=True)`, `Raster.attr_setup()`.

## What went wrong

- **Nothing failed that should have passed, so the tests were attacked.** Both new tests
  passed on their first run. 22 deliberate faults (rounding down, a sign, the half, Q as
  signed, colour halves exchanged, the count, the mode bit, the library's packing): 22 of
  22 stopped.
- **The long edge's step has 17 bits.** I first meant to take it from the list's word 5. An
  edge a sixteenth of a pixel high and 2,048 pixels wide steps by more than 32,767; word 5
  wraps. Such a triangle has one row and never uses "per row", but its words would not be
  the exact ones. The model takes the step from the vertex positions; the fault "step from
  the 16-bit word" is stopped by one test only, the one against the exact arithmetic.
- **A test of mine asked for a list longer than 30 words**; the new one has 28 there. The
  test's constant, not the model.
- **The first run of the model's edit did nothing**: `python` is not on the path before
  `scripts/env.sh`. Run again with it.

## What was measured

- The exact words for 43,335 attributes of 10,445 triangles (2,252 with a gradient outside
  32 bits), and for any words at the vertices of more than 3,000 triangles. No word off.
  Depth's and colour's words are the library's of today in every one.
- The model's 157 tests (50 of them in three formats, 7 once): all pass.
- The demo on the model, frames 0, 9, 30, 77: 0 pixels, 0 depths differ from the `gradients`
  format. Two scenes of 60 random triangles in perspective: 2 and 3 pixels of
  76,800 differ, none by more than one step of a part.
- The texture's words against the library's own (rounded once, at the end): up to 6 apart
  around a screen, 14 of 35,748 more than 1 apart; over the whole range up to 2, 5 of
  13,806. (Triangles thinner than a pixel left out.)
- Words for the demo's first frame, 11 triangles: 646, 503 as `positions`, 362 as
  `vertices`.
- Sizes without sign, 140,000 values a set: a gradient's dividend 50 and 53 bits, the
  start's 55 and 64; for any words at all 54 and 68 (worked out, not measured). Area 32.

## What is not built

- Any hardware: `rast_attr_setup`, the wiring, the bit in `rast_regs`. The board is
  untouched.
- The demo and the on-board check do not send this list (they will ask the design, as they
  do for edge setup).
- The C++ player.

## Checks run

- `sim/cocotb/test_raster_model.py`: 157 passed.
- 22 faults, each against the whole file: 22 stopped.
- `make check`: 167 tests passed (the model's, and the hardware's tests that read the model, run again), 15 proof files pass (none had to run), exit 0.

## Angles for a write-up

- The same six words from three submission formats, and one test file run three times.
- "Exact for what?": rounding at the vertices moved 2 pixels in 76,800 and none in the demo.
- A 17th bit that only a comparison with exact arithmetic could find.
