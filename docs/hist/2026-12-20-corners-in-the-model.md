# Edge setup in the FPGA, step 1: the list of vertex positions in the model and the library

*2026-12-20 · Python only, no hardware · `sim/models/raster_model.py`, `sw/host/raster.py`*

The first of five steps of `docs/edge-setup.md`. Before any hardware, the reference model
says what the FPGA is to work out from a triangle's three vertices, and the library can send
a triangle in that format. Every test of the model now runs twice, once in each submission
format.

## The decision

The user's: "go with the first step - corners list in model and library". Mine, on the way:

- **Where the vertex position words go.** Into the list's places 0 to 5, the same places
  that the first six of the nineteen old words have; after word 5 the count goes on at 19.
  When the list is complete, words 0 to 18 are made from words 0 to 5, in place. So while
  words come in, the mode bit changes one thing, the count, and a bit that changes within a
  list needs no rule of its own.
- **Vertices out of order are rejected.** The model has to say what the hardware does with
  any six words. "Whatever the divider makes of an edge that goes upwards" is not something
  to write down, and two comparisons are cheap.
- **A rejected triangle is not counted** as a triangle.
- **The hardware of today stays the default.** `RasterModel(..., edge_setup=True)` has the
  list; without it the model drops mode bit 11 as the RTL does, so the tests that compare
  RTL and model go on as they were until the hardware has the bit (step 4).

## How it works

`edge_setup_words(verts, height)` in the model is the definition, twenty lines:

    first row of a y:  (y + 7) >> 4
    top, bottom, middle from the three y, held to the surface
    direction from the sign of one sum of two products
    an edge:  p = (xa - 8) * dy + dx * (16 * row + 8 - ya) + 16 * dy - 1
              x, e = divmod(p >> 4, dy);  step, n = divmod(dx, dy);  d = dy

The library's `triangle_words(..., edge_setup=True)` returns the six words and then the
interpolants' words as before; `Raster.edge_setup(True)` sets the mode bit and sends such
lists. The interpolants' words count from the long edge's first pixel, which the library
works out as it always did; that this is the FPGA's pixel too is what "the same picture in
both formats" tests.

## What was checked

- **Both formats.** A fixture runs each of the 50 tests of the model that draw twice, with
  the list of edge parameters and with the list of vertex positions: 105 pass (50 twice, 5
  once). These tests compare with the plain statement of a triangle (centres inside, by the
  three edge equations), not with each other.
- **Edges against the library's**, `test_edge_setup_gives_the_library_s_edges`: 30,000
  triangles (around a small surface, over the whole range, flat tops and bottoms, thin, on
  one line, between two rows): the same direction, rows and whole steps; each edge at the
  same pixel in every row, over more than 500,000 rows; e and n below d; rejected in the
  same cases; two vertices with one y in either order.
- **The list**, `test_the_list_of_positions`: lengths, the count, six ways of being
  rejected, the height taken when the list is complete; and 600 random triangles with every
  mix of features into two models, one in each format: the same memory, the same order of
  writes, the same depths and counters, and 13 words less a triangle.
- **17 deliberate faults** in `edge_setup_words`, the list's count and the library's list of
  vertex positions, one at a time: all stopped, each by at least one of the two new tests.
- `make check`: lint clean; 111 tests pass (the model's, and the six of the hardware that
  read the model or the library); no proof reads either.

## What went wrong

- **My new argument was hidden by a list of the same name.** `triangle_words` got an
  argument `corners` (it is `edge_setup` now), and a few lines down the function had a local
  list called `corners`. The argument was true whatever the caller said, every triangle went
  out as vertex positions, and 51 tests failed at the first run, most of them in the variant
  that should not have changed at all. The list is called `given` now.
- **Three mistakes in my own new test**, each found by its first run: a depth buffer not
  cleared (so nothing was drawn, rightly), a register name that does not exist, and an
  example triangle whose one row had no pixel in it.

## What is not built

Everything in hardware: the divider, the edge setup module, the register block's count, the
mode bit in the RTL. The library does not send vertex positions unless told to, and the
board's design would take such a list for one of the other format.

## Angles for a write-up

- The model first: twenty lines of Python are the specification the hardware will be
  compared with, word for word.
- Run every test twice with one fixture, and find out which tests were about the words and
  not about the picture.
- A parameter that is always true: shadowed names, and why the "unchanged" variant failing
  was the clue.
