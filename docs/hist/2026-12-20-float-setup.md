# The library's triangle set-up in floating point

*2026-12-20 · PC library only, no change to the FPGA · `sw/host/raster.py`*

The study of the same day (`2026-12-20-setup-without-fractions.md`) found that 64-bit floating
point gives the same parameter words as exact fractions. This step puts that into the library:
`triangle_words` works the stepped values (depth, colours, texture, the level's word) out in
floating point, 17.7 microseconds a triangle against 156.6. The exact way stays, behind
`exact=True`, as the reference that a test compares against.

## The decision

After the study I named two things that could follow: the library in floating point, then the
edges in the FPGA. The user's answer was "there was some commits while you did your spike,
proceed carefully". I took that as a go-ahead for the first of the two, the one that changes
no hardware, and did not start the second.

## How it works

- `FloatPlane` is `Plane` with floats: the two steps of the plane through the corners, each
  times 65536 and rounded, and the value at the first pixel's centre. The values have 32 bits
  and a float's mantissa 53, so 21 are to spare for what each operation's rounding leaves.
- `perspective_floats` makes S, T and Q from u, v and w; `mip_base_float` the level's word.
- The edges were whole-number arithmetic before and are untouched: which pixels a triangle
  has does not depend on any of this.
- One case needed its own rule. A texture that does not move across a triangle (its three
  corners at one place in it) has steps of exactly 0 in fractions, and the level's word says
  so (0x8000). In floating point, in perspective, S and Q each have a step and "S's step
  minus S/Q times Q's step" leaves a crumb where 0 should be; a logarithm of a crumb is a
  level. So the library looks at the corners (`still`) and does not ask the arithmetic.

## What was checked

- **Words.** `sim/models/setup_study.py hunt`: of 100,000 random triangles around a screen
  (6.2 million words), none differs from the exact words. Of 100,000 extreme ones (huge,
  slivers, smaller than a pixel, w up to 4096 times apart), 20 have a word that differs, by
  1 in its last bit.
- **Pictures on the model.** Three frames of the demo and two scenes of 60 random textured
  triangles: no pixel and no depth differs from the exact way's.
- **A new test**, `test_set_up_in_floating_point_gives_the_exact_words`: 3,000 triangles
  around a screen must give the same words; 3,000 extreme ones may be 1 off in a stepped
  value, in at most 3 triangles, and never in an edge; 2,000 more with each feature alone;
  the standing texture.
- **Eight deliberate faults** in the new code, one at a time (a step cut off instead of
  rounded; the start value without its half unit; from the pixel's corner instead of its
  centre; the row step without the edge's whole pixels; Q cut off; the texture not brought
  near 0; the standing texture not told apart; the level's word without its bias). All eight
  were stopped, each by the new test; two of them (the step cut off, Q cut off) by nothing
  else: errors of one last bit, which the tests that look at pixels allow.
- `make check`: lint clean; the 57 tests that read the library ran and pass (21 test files
  were passed over as untouched); no proof reads the library. The full run with `FRESH=1`,
  which the rule asks for before a merge, has not been made.
- **The board** (design unchanged, no reload): triangle check with seeds 1 and 2, all ok;
  the demo, 300 frames, 59.6 a second, 1.74 ms of the FPGA's time a frame, as before.

## What it gives, and what not

Time: the demo's 394 triangles, best of three: exact 156.6 microseconds each, the library now
17.7. For the demo's 11.8 triangles a frame that is 1.8 ms a frame down to 0.2 ms on the PC.
The demo's frame rate does not change: it was at the display's 60 a second already, and what
limits a busier scene is the serial line (about 2,300 triangles a second), not this.

## What went wrong

- The study put its own function in the library's place to draw pictures, and its reference
  called the library, which was now itself: a TypeError on the first run. It keeps the
  library's function under a name of its own now.
- The eighth fault's line stands in the file twice (the exact way has the same); the first
  script stopped on that and I applied it by hand to the float way.
- Seeing commits that were not mine, I moved the work to a separate working tree in a
  temporary directory. The user said that was not needed: they had finished on their branch
  and would give notice before working in the tree. Moved back, the extra tree removed.

## Angles for a write-up

- A change whose test is "nothing changes": the old way kept as the reference, and both
  run side by side on thousands of triangles.
- Exactly 0, and nearly 0: the one place where fractions gave something floats cannot.
- Faster by nine times and no frame more: the measure of where the time goes.
