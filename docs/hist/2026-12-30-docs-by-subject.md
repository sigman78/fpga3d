# The documents, by subject and not by plan

*2026-12-30. Asked for by the user: archive what is done, put together what belongs together, bring the rest up to date, point to sibling projects by their address, check the reference model, and a new README.*

## What was wrong

Every larger change of the last two weeks began with a design document, and the design stayed where it was when the thing was built, with notes added. So there were sixteen of them, and to know how a texture is
read one had to read four, in the order in which they were written, and notice which parts a later one had overtaken. `design.md` had grown a second description of the same things. And `docs/README.md` listed
22 single history entries.

## What there is now

- **A document for each subject**, in the present tense, checked against the code: `triangle-setup.md`, `texturing.md`, `colour-and-alpha.md`, `graphics-api.md`, `performance.md`, `ft232h-link.md`,
  `timing-notes.md`, `plan.md` (what is open, and only that), `glossary.md`. They keep the reasons that somebody needs who changes the thing, and end with links to where they came from.
- **`archive/`** has the sixteen designs and plans as they were, and the notes "From a register bus to a data plane", which were the second half of `command-stream.md`. Only their links were changed.
- **`hist/`** has an index by subject.
- **`design.md`** is half as long: how the parts fit together, with a link where a part is described.
- **`scripts/check_refs.py`** says which files named in documents and comments do not exist. There were 54 such references before; now there are none.

## What the check against the code found

The Python reference model does what the RTL does; the tests see to that. Of its text a few lines were out of date (one bit of `RAST_BLEND` described as "additive", two counters, a section in the wrong place).
Around it there was more:

- `sim/models/persp_colour_study.py` had stopped working when 1/w became a floating point number. It runs again and gives the numbers that its document has.
- `gpu.Stats.words`, from which `walk.py` prints kilobytes a frame, left out 1/w for vertices with a colour in perspective and no texture. It has a test now.
- DEF-09 said that beyond the end of the depth buffer pixels are drawn as if the depth test were off. They are not drawn at all. DEF-06 cannot be reached since the FPGA makes all edges itself.
- Headers in `rtl/rast/` still said that the PC works out the edges, and that a triangle's setup has thousands of clocks to spare. It is what small triangles wait for.
- `scripts/bench_grid.py` measured too short. It drew 5,400 triangles, 12 to 17 ms, and the last answer comes in the link's steps of 1 ms, so a rate was one of a few values: 450,000 (12 ms), 415,000 (13 ms), 318,000 (17 ms).
  One and the same bitstream gave 450,000 and 415,000 for the same list, and for a while that looked like a difference between lists and strips. It draws for half a second now: 471,000 a second with depth only and 351,000 with everything
  on, lists and strips alike, and the same on the bitstream before the start screen. FT232H rates in earlier entries can be too low by about a tenth, for the same reason.

Three names that nothing used were removed (`colour_words`, `BUSY`, `alloc_vertices`).

## What was left

- The model can be made without the second texture, vertex alpha, the colour combine mode, the mix of two textures and colour in perspective, and `raster.py` has a `has_...()` for each capability and a way
  round where one is missing. Since version 3 of the registers every design has them all, so only tests get there. Whether that goes is a decision about the library's promise to other designs, and not made here.
- The C++ model in [vgafpga-demo](https://github.com/sigman78/vgafpga-demo) is of 2026-12-20: it takes triangles in a format that is gone, and has no vertex buffer, blending or second texture. The reference is the
  Python model.
