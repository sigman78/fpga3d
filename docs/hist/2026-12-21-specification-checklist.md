# A specification as a checklist, and the first two gaps looked at

*2026-12-21, on `main`. The graphics unit got a specification: its limits and every
capability with a status. Two of its gaps were studied the same day: colour that is not
perspective correct (planned, for later, with vertex alpha) and culling that worked for
indexed triangles only (now in the library for the others).*

## How it came about

The user: "what we are missing is the gpu specs, i think - so we keep adding features one by
one accidently. I think we need write a spec first and run a checklist of what is implemented
and what is not." With the sections to start from: depth, pixel depth, texture formats,
vertex and attribute ranges, vertex combinations, shading, depth test, blending, texture unit
modes, mip levels; and four marks: done and working, planned, needed for completeness, and
deliberately unsupported.

## The specification

`docs/gpu-spec.md`, written from the registers' table (`rast_regs.sv`), the reference model's
description, the units' headers and the plan. Thirteen sections, a table of limits, and five
statuses: the user's four, with "not to be added" split in two. **No** is what a document
already says will not come (transform and lighting, clipping, sorting, Glide's registers).
**No?** is what the writer of the list proposes not to add (stencil, a second texture unit,
8-bit texel formats and twenty more): a proposal is not a decision, and the list at the end
asks for one.

Things the survey turned up that no document said in one place:

- The depth buffer is 76,800 words whatever the target's size.
- Only texture coordinates are perspective correct; colour is linear on the screen.
- Culling was for indexed triangles only.
- Which words a vertex has follows from the render state, in six combinations.
- Texture addressing has one mode, repeat; there is no scissor rectangle; one bit chooses
  the filter for enlarging and reducing alike.

Eleven missing items came out, clamp addressing and a scissor rectangle first.

## Perspective-correct colour: studied, planned for later

The user asked how hard it would be to "unify perspective correct interp to colors too (how
real 3d behaves?)".

Real hardware of this class does what this design does: the Voodoo 1 and 2 and the N64
correct the texture coordinates only. The PowerVR 2 lists perspective-correct shading, the
OpenGL specification's formula is correct for every attribute but lets an implementation be
linear, and everything since Direct3D 10 is correct unless asked not to be. (From memory,
not looked up.)

Here the per-pixel division already makes one reciprocal of Q and multiplies S and T by it
(`rast_persp.sv`). Colour would be three more products by the same reciprocal:

- pixel pipeline: 3 more multiplier blocks of 156 (32 in use), some hundreds of LUTs for
  three more shifters, no clocks a pixel;
- primitive assembly: colour times Q at the three vertices, 30 to 55 clocks more for a
  shaded triangle in perspective;
- attribute setup: nothing expected, colours go through the same datapath as S and T;
- the vertex: 1/w goes with perspective, not with texture, so a seventh combination
  (x, y, z, colour, 1/w);
- most of the work is the model, the library, the tests and the documents.

With perspective off Q is a fixed power of two and the division is exact, so the unified
path should draw every pixel as today. The trap is rounding: the division comes out a
little small, and white must stay 255.

Decision (user): "Agreed on color interp - plan it for later." It is Planned in the
specification, together with vertex alpha, which takes the same path.

## Culling: the library does it for single triangles

The modes are complete: off, clockwise, counter-clockwise, with strips and fans counted
rightly. What was not uniform is where it works. A triangle sent by itself reaches the FPGA
with its vertices already sorted from top to bottom by the PC, so the FPGA never sees the
order they were given in. Three ways were put to the user: cull in the library (the PC knows
the winding from its own sort, and a culled triangle is then not sent, which saves the link);
a hint to the FPGA (a state write per triangle, since no word has a spare bit); or single
triangles through the vertex buffer (82 bytes where it is 73).

Decision (user): "Agreed on library culling."

`Raster.triangle()` has `cull="cw"` or `"ccw"` as `draw_indexed()` has, decided from the
positions as they are sent (the sign of the area, the FPGA's rule), in all four submission
formats, and returns whether the triangle was sent. A new test compares it with the FPGA's
verdict on the same three vertices drawn as an indexed triangle, for 300 random triangles in
each format; with the comparison turned round it fails at once.

## What went wrong on the way

- In the study the writer told the user that a culled indexed triangle is dropped "about 8
  clocks into edge setup". The winding is known then; the design acts on it only when edge
  setup is done, about 150 clocks later (`rast_regs.sv`, and `vertex-buffer.md` says so).
  Found while writing the specification's row, and corrected there.

## Angles

- Stopping edge setup when the winding is known and unwanted is a small change by itself
  and saves about 140 clocks on every culled triangle: half of a closed mesh.
- The "No?" list is the next thing the user decides; until then nothing on it is a decision.
- The specification is only as true as its last update: every change to what the unit can
  do has to change its line in the same commit.

## Later the same day: references

The user, after two of the list's items had been built and talked about by their place in a
numbered list that then had to be renumbered: "lets mark features/defects/etcs with references
like best engineering practices (to refer to them later)".

Every row of every table got a reference, an area of three letters and a number: `TGT-12` is
the scissor rectangle, `TEX-12` clamp addressing, `BLD-10` the multiplying blend. 164 items
in 13 areas, limits and measured speeds included. The rules are the ones requirement lists
keep: a reference is for good, never renumbered and never given to another item; a new item
takes its area's next free number wherever it sits in its table; a dropped item stays,
struck through. The file's own cross-references ("section 4") and its summary lists now
cite references, and the "No?" list became a table by area.

Defects were not in the file at all: it listed what is not built, not what is wrong with
what is. A section 14 has them now as `DEF-01` to `DEF-10`: the six open findings of the
review of 2026-12-19 (copied, not looked at again), two rough edges of the command stream,
the fetch for nothing at a clamped edge, and the depth buffer that silently ends after
76,800 pixels of a larger target. The review's verification gaps are not defects and were
left where they are.

One figure was found stale on the way: the demo's load (`SPD-07`), which the window added
that afternoon had changed.
