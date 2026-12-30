# Goal: 10,000 triangles a frame

*Note of 2026-12-30: with version 3 of the registers every triangle comes from the vertex buffer, and `RAST_PARAM`, `RAST_MODE` bit 11 and the formats `pc_setup` and `unindexed` are gone (`draw-calls.md`, step 2). What the text says of them no longer matters.*

*Proposal, 2026-12-20. Nothing here is designed or built. The clock counts under "needed" are
estimates made from the code as it is; the counts under "today" are from the modules' headers
and the board's measurements. Two decisions at the end are the user's and are open.*

The question that led here: with the link to the PC no longer a limit (a faster one is assumed,
see `command-stream.md`), what does it take to draw 10,000 triangles a frame?

## The budget

| | |
| --- | --- |
| Clock | 83.33 MHz: 1,388,889 clocks a frame at 60 frames a second |
| 10,000 triangles a frame at 60 frames a second | 600,000 a second: **139 clocks a triangle, for everything** |
| The same at 30 frames a second | 278 clocks a triangle |
| A triangle at 320x240 with an overdraw of 3 | about 23 pixels over about 6 rows |

*(Since this was written, both on 2026-12-21: the bounded division, `attribute-setup.md`, took
attribute setup from 1,762 clocks to 1,048; then the reciprocal and the pipeline of
`attribute-reciprocal.md` took it to 64, and setup of such a triangle from about 2,000 to about
320. That is the first of this proposal's front-end steps, done for attribute setup alone:
primitive assembly (about 100 clocks) and edge setup (about 150) are now the larger part, and
nothing overlaps yet. The figures below are as they were on 2026-12-20.)*

Today a triangle with every attribute on costs about 2,000 clocks of setup alone (primitive
assembly 25 to 120, edge setup about 150, attribute setup 1,760), and setup does not overlap
drawing. That allows about 41,000 such triangles a second, 690 a frame. The goal is 14 times
that, so this is a new front end, not a tuning of the one there is.

## Why setup stays in the FPGA

The other way to take setup out of the frame is to do it on the PC and send the `pc_setup`
format (now obsolete), as the first stage of this project did. It does not reach the goal either:

- A triangle in that format is 62 words with everything on. Loaded at one 16-bit word a clock
  that is 62 of the 139 clocks, before a pixel is drawn.
- It is 74 MB a second on the link, against about 14 MB a second for a mesh as vertices and
  indices (about 12 words a triangle).

So: vertices and indices in, setup in the FPGA, and setup made fast.

## What has to change, front to back

| Stage | Today | Needed | How |
| --- | --- | --- | --- |
| Primitive assembly | 25 to 120 clocks | about 5 | The vertex buffer read a whole vertex at a time, not 16 bits at a time (five block RAMs side by side in place of four in a row); in a strip only one vertex of a triangle is new. u/w and v/w multiplied once a vertex when it is loaded, not once a triangle |
| Back-face culling | after edge setup (since 2026-12-21 ten clocks into it: 39 clocks a culled triangle with depth only, 98 with everything on, where assembly's products come first) | about 10 clocks for a culled triangle | The sign of the area from two multiplications, before any division. Half of a closed mesh leaves here |
| Edge setup | about 150 | about 25 | Three dividers side by side, or a reciprocal and a correction step, which keeps the result exact |
| Attribute setup | about 1,760 | about 40 | One reciprocal of the area a triangle, normalised (shifted so that its first bit is set), then multiplications in a pipeline, the seven attributes going through one datapath after another. Roughly 30 to 40 of the 136 multipliers that are free |
| Hand-over to the rasteriser | words written one at a time into the 62-word parameter list | 1 clock | A second parameter set, filled in parallel and swapped |
| Overlap | each stage waits for the one after it | a triangle every 40 clocks or so | Assembly, edge setup and attribute setup each work on a different triangle; a short queue of triangles that are ready in front of the rasteriser. The render state travels with each |

## The rasteriser needs work too

- **It waits for its pipeline to empty after every triangle.** `working` stays high until the
  triangle's last pixel has left the pixel pipeline (about 40 stages) and been written. At
  10,000 triangles a frame that is about 400,000 clocks, 29 % of a frame at 60 frames a second,
  in which no pixel starts.
- **Removing that wait has a hazard.** With the next triangle's pixels behind the last one's,
  two pixels of one address can be in the pipeline together. The depth is asked for at stage
  35, compared at stage 38 and written a clock later: a second pixel of the same address that
  asks within those clocks compares against the old depth. (The engine has a check in
  simulation for exactly this, which cannot fire today.) It needs the written depth forwarded
  to the comparison, or the walk held for those few clocks on an address match.
  *(Since 2026-12-29 the depth is read in front of the texture and still written at the end: some 50 clocks lie
  between the two, not four. Going on without the wait then needs a list of the places that are on their way, or triangles that do not
  overlap. In the Quake 2 level the wait is 0.2 to 0.5 ms a frame: `hist/2026-12-29-depth-test-first.md`.)*
- **A row costs four clocks of preparation** before its pixels. For a triangle of 23 pixels in
  6 rows that is 24 clocks of preparation against 26 of pixels. One or two clocks a row would
  be worth as much as anything in the pixel path.

## Does it fit

After the changes, by these estimates:

| | Clocks |
| --- | --- |
| A drawn triangle on the rasteriser's side: start, 6 rows, 23 pixels | about 55 |
| A culled triangle | about 10 |
| 5,000 drawn and 5,000 culled | about 325,000 |
| Clearing depth and colour | about 80,000 |
| **A frame** | **about 405,000 of 1,388,889: 30 %** |
| The same with the wait for the pipeline kept | about 45 % |

The setup pipeline at about 40 clocks a triangle keeps up with the 139 there are. With all
10,000 drawn and none culled the frame is about 45 % (60 % with the wait kept). So the goal fits
at 60 frames a second with room, if the estimates hold; they are the weak part.

## What it costs

- **Setup is no longer exact.** A product with a reciprocal is not the quotient rounded to the
  nearest, which is what the model and every setup test define today (`attribute-setup.md`,
  "How precise"). The model follows the hardware instead of the PC's arithmetic, the rule for
  precision is read again for it, and the tests that compare word for word are rewritten
  against the new definition.
- **Timing.** The design meets 83.33 MHz in 7 of 8 placements. A wide multiplier datapath is
  the kind of thing that costs that margin.
- **Size.** The three setup modules are rewritten, the vertex buffer's layout changes, and the
  rasteriser's start and end change. The register map need not.

## Order of work

Each step is useful by itself and is measured before the next:

1. Hand-over in parallel and two parameter sets, so that setup overlaps drawing. No change to
   what is worked out. *(Done 2026-12-29: `hist/2026-12-29-setup-overlaps-drawing.md`. The three
   parts of setup still follow one another.)*
2. Attribute setup with a reciprocal: 1,760 clocks to about 40, the largest single gain, and
   the step that changes the definition.
3. Edge setup.
4. The wide vertex buffer and culling before setup.
5. The rasteriser: no wait between triangles, shorter row preparation.

Before step 1, two counters would say how the busy time splits today between setup and pixels
(`command-stream.md`, "What to measure before building any of it").

## Open decisions

1. **60 or 30 frames a second.** At 30 the budget is 278 clocks a triangle and step 5 can be
   left out.
2. **Whether setup may stop being exact.** If not, exact dividers side by side bring setup to
   about 500 clocks, which is not enough for 10,000 a frame at either rate.

## Not looked at

- The link itself, and the packet layer of `command-stream.md`.
- 640x480: the depth buffer is in block RAM and holds 320x240. In the SDRAM a depth test costs
  3.4 to 4 clocks a pixel (`review-2026-12-19.md`).
- The texture cache with many small triangles of many textures.
