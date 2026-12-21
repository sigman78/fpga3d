# The library's triangle setup in floating point

*2026-12-20 · PC library only, no change to the FPGA · `sw/host/raster.py`*

The study of the same day (`2026-12-20-setup-without-fractions.md`) found that 64-bit floating
point gives the same parameter words as exact fractions. This step puts that into the library:
`triangle_words` works the interpolants (depth, colours, texture coordinates) and the LOD base
out in floating point, 17.7 microseconds a triangle against 156.6. For one commit (`f40f303`)
the exact way stayed behind `exact=True`; then the fractions were dropped from the library,
and the reference that a test compares against is the study's whole-number arithmetic.

## The decision

After the study I named two things that could follow: the library in floating point, then edge
setup in the FPGA. The user's answer was "there was some commits while you did your spike,
proceed carefully". I took that as a go-ahead for the first of the two, the one that changes
no hardware, and did not start the second.

Dropping the fractions was the user's, on seeing the two side by side: "I think we can safely
drop old fraction arith and keep reference in history and some comments". Mine: what the
reference is afterwards. A test that says "the same words as before" needs a "before", and
the study had one that owes nothing to the library: class `Whole`, the same definitions in
whole numbers of any size. So the test and the study compare against that, and the library
has one way of doing each thing, under the old names (`Plane`, `perspective_values`,
`mip_base`).

## How it works

- `Plane` (for one commit `FloatPlane`, beside the old one): the two gradients of the plane
  through the vertices, each times 65536 and rounded, and the value at the first pixel's
  centre. The values have 32 bits and a float's mantissa 53, so 21 are to spare for what
  each operation's rounding leaves.
- `perspective_values` makes S, T and Q from u, v and w; `mip_base` the LOD base.
- The edges were whole-number arithmetic before and are untouched: which pixels a triangle
  has does not depend on any of this.
- One case needed its own rule. A texture that does not move across a triangle (its three
  vertices at the same texture coordinates) has gradients of exactly 0 in fractions, and the
  LOD base says so (0x8000). In floating point, in perspective, S and Q each have a gradient
  and "S's gradient minus S/Q times Q's gradient" leaves a crumb where 0 should be; a
  logarithm of a crumb is a mip level. So the library looks at the vertices (`still`) and does
  not ask the arithmetic.

## What was checked

- **Words.** `sim/models/setup_study.py hunt`: of 100,000 random triangles around a screen
  (6.2 million words), none differs from the exact words. Of 100,000 extreme ones (huge,
  slivers, smaller than a pixel, w up to 4096 times apart), 20 have a word that differs, by
  1 in its last bit.
- **Pictures on the model.** Three frames of the demo and two scenes of 60 random textured
  triangles: no pixel and no depth differs from the exact way's.
- **A new test**, `test_set_up_gives_the_exact_words`: 3,000 triangles around a screen
  must give the same words; 3,000 extreme ones may be 1 off in an interpolant, in at most
  3 triangles, and never in an edge; 2,000 more with each feature alone; the standing
  texture.
- **Deliberate faults** in the new code, one at a time (a gradient cut off instead of rounded;
  the start value without its half unit; from the pixel's corner instead of its centre; the
  gradient per row without the edge's whole pixels; Q cut off; the texture not brought near 0;
  the standing texture not told apart; the LOD base without its bias; and, after the fractions
  went, the move towards 0 by half a period too much). Eight of eight before the fractions
  were dropped and nine of nine after were stopped, each by the new test; two of them (the
  gradient cut off, Q cut off) by nothing else: errors of one last bit, which the tests that
  look at pixels allow.
- **Before the fractions went**: the whole-number reference against them, 101,965 triangles
  (50,000 around a screen, 50,000 extreme, 200 frames of the demo): the same words in all.
  **After**: the library against the library of `f40f303`, 61,965 triangles: the same words
  in all; the hunt over 200,000 again, with the new reference: 0 and 20, as before.
- `make check`, both times: lint clean; the 57 tests that read the library ran and pass (21
  test files were passed over as untouched); no proof reads the library. The full run with
  `FRESH=1`, which the rule asks for before a merge, has not been made.
- **The board** (design unchanged, no reload): triangle check with seeds 1, 2 and 3 and on
  the screen, all ok; the demo, 300 frames, 59.6 a second, 1.74 ms of the FPGA's time a
  frame, as before.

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
- **Dropping the fractions, I dropped five functions more.** The script that took the old
  code out removed "from the old LOD-base function to `triangle_words`", and between
  those two stood the texture's own functions (`morton`, `sides`, `place_in`,
  `level_sizes`, `texture_words`), 77 lines. The study's first run said so at once
  (no `texture_words`). Put back from the commit; then read the whole difference line by
  line to see that only fraction code was gone.
- The study's "sizes in bits" for the fixed way depend on the triangles drawn: a start
  value's dividend was 64 bits at most in the run with 4,000 extreme triangles and 65 in a
  later one with 1,000 others. The divider's size is a thing to prove, not to sample.
- Seeing commits that were not mine, I moved the work to a separate working tree in a
  temporary directory. The user said that was not needed: they had finished on their branch
  and would give notice before working in the tree. Moved back, the extra tree removed.

## Angles for a write-up

- A change whose test is "nothing changes": the old way kept beside the new for one
  commit, then a third statement of the same thing as the reference, so the old can go.
- Exactly 0, and nearly 0: the one place where fractions gave something floats cannot.
- Faster by nine times and no frame more: the measure of where the time goes.
