# History

One entry for each change or decision: what was built, what was found on the way, and why it went the way it did. An entry says what was so on its day, with the names of that day; what is so now
is in the documents one level up. A new entry is `YYYY-MM-DD-topic.md` and gets a line here. The short log of all steps is `../worklog.md`.
Old names of things are in [../archive/README.md](../archive/README.md#old-names).

## Pixels: textures and filtering

| Day | Entry |
| --- | --- |
| 12-19 | [Textures: a store filled from the SDRAM, and four memories for four texels](2026-12-19-textures.md) |
| 12-19 | [Perspective: one division per pixel, done as a reciprocal and two multiplications](2026-12-19-perspective.md) |
| 12-19 | [Mip levels: the right level of the texture for every pixel, from a count the divider already had](2026-12-19-mip-levels.md) |
| 12-19 | [A texture cache: textures stay in the SDRAM, and pixels learn to wait](2026-12-19-texture-cache.md) |
| 12-19 | [Trilinear filtering: every pixel goes through twice](2026-12-19-trilinear.md) |
| 12-19 | [Textures that are not square, and why the block stayed at 64 words](2026-12-19-non-square-textures.md) |
| 12-19 | [Where textures go, textures that are drawn, and counters](2026-12-19-texture-placement-and-drawn-textures.md) |
| 12-20 | [A register on the display fetch's answers](2026-12-20-fetch-answer-register.md) |
| 12-21 | [A scissor rectangle, and textures that stop at their edges](2026-12-21-scissor-and-clamp.md) |
| 12-29 | [Oblique walls: blurred, and a seam at the corner](2026-12-29-oblique-walls.md) |
| 12-30 | [A place on a whole sixteenth of a texel stays there](2026-12-30-whole-sixteenths.md) |

## Pixels: colour, alpha, depth, fog

| Day | Entry |
| --- | --- |
| 12-19 | [Fog: a table of 64 amounts, and no bytes per triangle](2026-12-19-fog.md) |
| 12-19 | [Alpha blend: built, proved, and parked for timing](2026-12-19-alpha-blend-parked.md) |
| 12-20 | [Alpha blending, brought back](2026-12-20-alpha-blend-back.md) |
| 12-20 | [Depth state: compare function, clear value, depth only](2026-12-20-depth-state.md) |
| 12-21 | [An alpha for every pixel: texture alpha, the alpha test, blending by it](2026-12-21-pixel-alpha.md) |
| 12-21 | [Two more blend modes on the one multiplier (BLD-10, BLD-16)](2026-12-21-blend-modes.md) |
| 12-21 | [Depth bias: the choices, before anything is built (DEP-08, DEP-12)](2026-12-21-depth-bias-choices.md) |
| 12-22 | [Vertex alpha: where it fits, and what it is a factor of](2026-12-22-vertex-alpha-design-and-model.md) |
| 12-22 | [Vertex alpha in the FPGA](2026-12-22-vertex-alpha-in-the-fpga.md) |
| 12-22 | [The colour combine mode: model and library](2026-12-22-colour-combine-model.md) |
| 12-22 | [The colour combine mode in the FPGA](2026-12-22-colour-combine-in-the-fpga.md) |
| 12-22 | [Colour and alpha in perspective: model and library](2026-12-22-colour-in-perspective-model.md) |
| 12-22 | [Colour in perspective, in the FPGA](2026-12-22-colour-in-perspective-in-the-fpga.md) |
| 12-22 | [Colour in perspective in the demo: a lit floor](2026-12-22-demo-lit-floor.md) |
| 12-29 | [The depth test comes before the texture](2026-12-29-depth-test-first.md) |

## Two textures on a pixel

| Day | Entry |
| --- | --- |
| 12-21 | [Light maps: one texture unit visited twice, and a cache split in two](2026-12-21-light-maps-design.md) |
| 12-21 | [Light maps in the reference model and the library](2026-12-21-light-maps-model.md) |
| 12-21 | [Two textures, not "light maps"; and two more ways to combine them](2026-12-21-two-textures-not-light-maps.md) |
| 12-21 | [A texture cache that can be split in two](2026-12-21-split-cache.md) |
| 12-21 | [Triangle setup for two textures](2026-12-21-setup-two-textures.md) |
| 12-21 | [The engine draws two textures](2026-12-21-two-textures-engine.md) |
| 12-22 | [Two textures on the board](2026-12-22-two-textures-on-the-board.md) |
| 12-22 | [Mip levels for the second texture: the choices](2026-12-22-second-texture-levels.md) |
| 12-22 | [Two textures mixed by an alpha: model and library](2026-12-22-two-textures-mixed-model.md) |
| 12-22 | [Two textures mixed by an alpha, in the FPGA](2026-12-22-two-textures-mixed-in-the-fpga.md) |

## Triangles: setup in the FPGA

| Day | Entry |
| --- | --- |
| 12-19 | [First triangles: exact edges, a depth buffer, and a bug that was not there](2026-12-19-first-triangles.md) |
| 12-19 | [Whole triangles, a colour per vertex, and dithering](2026-12-19-whole-triangles-and-shading.md) |
| 12-20 | [The library's triangle setup in floating point](2026-12-20-float-setup.md) |
| 12-20 | [A spike: triangle setup without exact fractions](2026-12-20-setup-without-fractions.md) |
| 12-20 | [A rule for precision, and one division taken from the C++ player](2026-12-20-precision-rule.md) |
| 12-20 | [Interpolation by gradients stays; a design for edge setup in the FPGA](2026-12-20-edges-in-fpga-plan.md) |
| 12-20 | [Edge setup in the FPGA, step 1: the list of vertex positions in the model and the library](2026-12-20-corners-in-the-model.md) |
| 12-20 | [Edge setup in the FPGA, step 2: a divider that takes a clock for each bit](2026-12-20-serial-divider.md) |
| 12-20 | [Edge setup in the FPGA, step 3: the edge setup module](2026-12-20-setup-module.md) |
| 12-20 | [Edge setup in the FPGA, step 4: the module wired into the rasteriser](2026-12-20-corners-wired-in.md) |
| 12-20 | [Edge setup in the FPGA, step 5: on the board](2026-12-20-corners-on-the-board.md) |
| 12-20 | [Attribute setup in the FPGA: the plan](2026-12-20-values-in-fpga-plan.md) |
| 12-20 | [Attribute setup: the list of vertices in the model and the library](2026-12-20-values-in-the-model.md) |
| 12-20 | [The attribute setup module](2026-12-20-values-module.md) |
| 12-20 | [Attribute setup in the FPGA, step 3: the module wired into the rasteriser](2026-12-20-values-wired-in.md) |
| 12-20 | [Vertex buffer and indexed drawing, step 1: the design, the model and the library](2026-12-20-corners-kept-in-the-model.md) |
| 12-20 | [Vertex buffer and indexed drawing, step 2: the primitive assembly module](2026-12-20-gather-module.md) |
| 12-20 | [Vertex buffer and indexed drawing, step 3: wired in, and the timing that it cost](2026-12-20-corners-kept-wired-in.md) |
| 12-20 | [Vertex buffer and indexed drawing, step 4: on the board, with stage 3](2026-12-20-corners-kept-on-the-board.md) |
| 12-21 | [A culled triangle leaves as soon as its winding is known](2026-12-21-early-cull.md) |
| 12-21 | [The bounded division: attribute setup from 1,762 clocks to 1,048](2026-12-21-bounded-division.md) |
| 12-21 | [Attribute setup with a reciprocal: a study before any work](2026-12-21-reciprocal-study.md) |
| 12-21 | [Attribute setup with a reciprocal: 1,048 clocks to 64](2026-12-21-attribute-reciprocal.md) |
| 12-22 | [Three ways to send a triangle, with clearer names](2026-12-22-triangle-formats.md) |
| 12-22 | [The triangle LOD, made in the FPGA](2026-12-22-triangle-lod-in-the-fpga.md) |
| 12-29 | [The next triangle is set up while one is drawn](2026-12-29-setup-overlaps-drawing.md) |
| 12-30 | [One way to send a triangle, and 1/w as a float](2026-12-30-one-triangle-format.md) |
| 12-30 | [Triangle setup in two stages](2026-12-30-setup-in-two-stages.md) |
| 12-30 | [Triangles that draw nothing: who takes them out?](2026-12-30-triangles-without-pixels.md) |

## The graphics interface and the PC's part

| Day | Entry |
| --- | --- |
| 12-29 | [An interface that can say more than the FPGA can do](2026-12-29-graphics-api.md) |
| 12-30 | [Draw calls and meshlets: how the design came about](2026-12-30-draw-calls-design.md) |
| 12-30 | [Shared vertices: one way from a draw call to the FPGA](2026-12-30-shared-vertices.md) |
| 12-30 | [The old calls are gone, and the diagrams show today's design](2026-12-30-old-calls-removed.md) |
| 12-30 | [The next frame begins while this one is drawn](2026-12-30-frames-side-by-side.md) |
| 12-30 | [Why some frames of the Quake ride are late](2026-12-30-late-frames.md) |

## The Quake 2 level

| Day | Entry |
| --- | --- |
| 12-29 | [A level of Quake 2, on the reference model](2026-12-29-quake-level-on-the-model.md) |
| 12-29 | [The level on the board, live](2026-12-29-quake-level-on-the-board.md) |
| 12-29 | [Walking through the level, and how long a key takes to become light](2026-12-29-walking-and-lag.md) |
| 12-29 | [Where a frame's time goes](2026-12-29-where-the-time-goes.md) |
| 12-29 | [The sky only where it shows, and an input buffer that holds a frame](2026-12-29-sky-and-input-buffer.md) |
| 12-29 | [The level comes alive: lights, water, monsters](2026-12-29-the-level-comes-alive.md) |
| 12-29 | [A gamepad instead of the mouse, and where the game ends](2026-12-29-gamepad.md) |

## Links, memory, display, 2D

| Day | Entry |
| --- | --- |
| 12-19 | [A 2D accelerator before the triangles, and what it taught about timing](2026-12-19-2d-accelerator.md) |
| 12-19 | [The serial line at 3 Mbaud: one number changed, and what had to stay true around it](2026-12-19-serial-3-mbaud.md) |
| 12-21 | [The FT232H link, in simulation](2026-12-21-ft245-link-in-simulation.md) |
| 12-28 | [The FT232H link on the board: a disturbed clock, and a chip that trips over its own outputs](2026-12-28-ft245-link-on-the-board.md) |
| 12-28 | [The FT232H link as a second way into the main design](2026-12-28-ft245-link-in-the-main-design.md) |
| 12-30 | [A start screen](2026-12-30-start-screen.md) |

## Clock, timing and place and route

| Day | Entry |
| --- | --- |
| 12-19 | [Backing off: the system clock goes from 100 to 83 MHz](2026-12-19-system-clock-83mhz.md) |
| 12-19 | [1,759 flip-flops that only carried values](2026-12-19-fewer-flip-flops.md) |
| 12-19 | [Six cuts: from "four placements of eight" to all eight](2026-12-19-timing-cuts.md) |
| 12-19 | [Two more cuts: the trilinear mix, and "same row" said a stage earlier](2026-12-19-two-more-cuts.md) |
| 12-21 | [A register between the bus and everything on it](2026-12-21-bus-register.md) |
| 12-21 | [Timing after the reciprocal: from 6 of 8 seeds to 15 of 16](2026-12-21-timing-after-reciprocal.md) |
| 12-21 | [Routing congestion: where the wire was, and the block RAMs put in groups](2026-12-21-routing-congestion.md) |
| 12-30 | [The fog's slow paths](2026-12-30-fog-in-two-products.md) |

## How the work is done

| Day | Entry |
| --- | --- |
| 12-19 | [Six readers and no builds: a review of the whole design, and what it found](2026-12-19-design-review.md) |
| 12-19 | [Promises: what a proof assumes, checked where the design runs](2026-12-19-promises.md) |
| 12-20 | [The blinky taken out](2026-12-20-blinky-removed.md) |
| 12-20 | [A faster loop: run what changed, read more from a sweep](2026-12-20-faster-loop.md) |
| 12-20 | [Terminology pass: the standard names for things](2026-12-20-terminology.md) |
| 12-21 | [A specification as a checklist, and the first two gaps looked at](2026-12-21-specification-checklist.md) |
| 12-21 | [The design says what it has (CMD-05)](2026-12-21-capability-register.md) |
| 12-30 | [The documents, by subject and not by plan](2026-12-30-docs-by-subject.md) |
| 12-30 | [One kind of design](2026-12-30-no-designs-without.md) |
| 12-30 | [The design document begins with what it is for](2026-12-30-design-from-the-top.md) |

## The phases, in short

| Phase | What | When (2026-12) |
|---|---|---|
| 0 | Toolchain, first bitstream on the board | 18 |
| 1 | DVI output, test pattern | 18 |
| 2 | Serial host link and register bus, first proofs | 18 |
| 3 | SDRAM controller, self-test, framebuffer | 19 |
| 4 | 2D accelerator | 19 |
| 5 | Triangles with a depth buffer | 19 |
| 6 | Shading, textures, perspective, mip levels, trilinear, fog, texture cache, alpha blending | 19, 20 |
| 7, in part | SDRAM textures behind a cache; the FT232H link | 19, 28 |
| | Triangle setup and the vertex buffer in the FPGA | 20, 21 |
| | Depth state, blend modes, scissor, clamp, capability register | 20, 21 |
| | Two textures, vertex alpha, colour combine, colour in perspective | 22 |
| | Graphics interface, the Quake 2 level, depth test before texturing | 29 |
| | Shared vertices, one triangle format, setup in two stages, start screen | 30 |
