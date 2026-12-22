# Three ways to send a triangle, with clearer names

*2026-12-22, on `main`. GEO-05, GEO-17, CMD-05. Hardware, model, library, tests and documents; not placed, not on the board.*

There were four submission formats, one for each step on the way from "the PC does the triangle setup" to "the FPGA
does". The way is walked, and two of the names said little: "gradients" and "vertices" (an indexed triangle has
vertices too). The user decided:

| Before | Now | |
| --- | --- | --- |
| `gradients` | `pc_setup` | **obsolete**: kept and tested, for old designs and for comparing with. New programs should not use it |
| `positions` | removed | edge setup in the FPGA and attribute setup on the PC: a halfway stage |
| `vertices` | `unindexed` | three complete vertices, triangle setup in the FPGA |
| `indexed` | `indexed` | |

`pc_setup` stays because it is the check on the other two: the library's own arithmetic, against which the FPGA's setup
is compared.

## The mode bits

Edge setup and attribute setup had a bit each, 11 and 12, for the one format that wanted the first without the second. Now
bit 11 is triangle setup, both together. Bit 12 is not kept, reads 0, does nothing and is free for something else.

A bit that changes its meaning is what the version in `RAST_CAPS` is for: it goes from 1 to 2, the first time it moves. The
two capability bits stay, both set.

The library writes both bits all the same. A design of version 1 needs both for the same thing, and one of version 2 takes no
notice of the second, so one library drives both. Tried with the model of the day before as the design: 500 random triangles in
each format, the same pixels, depths and counters. A design with edge setup alone is sent `pc_setup`, which it takes too.

## In the hardware

`rast_regs.sv` has one flip-flop where it had two and a gate, `setup_on`. "Edge setup is done" had three
ways on (rejected, attribute setup, straight to the drawing) and has two. Nothing else moved. No synthesis was run for this.

## In the library

- `Raster.send_as(fmt)` is the one way to choose. `Raster.edge_setup()`, `Raster.attr_setup()` and `has_edge_setup()` are gone, and
  `--gradients` with them (`--format pc_setup`). An unknown name is refused.
- `triangle_words(..., fpga_setup=True)` in place of two options.
- A new `Raster` asks the design for the last format it has (`format_of`), and `Raster(..., fmt=)` or `send_as` chooses another. At
  first it went on beginning with `pc_setup`, since every design takes that; but then a program that says nothing gets the obsolete
  one (the user agreed to the change, the same day). It costs three reads when a `Raster` is made.

## Tests

The rasteriser's bench runs in three formats where it ran in four. Its test of `positions` lists went into the one of vertices
lists: the shapes, the lists that are rejected, the height that counts at the last word, bit 11 turned on and off within a
list, the wait behind a list, resets in the middle of setup. New: bit 11 alone and bit 12 in all combinations, written
as they are (the library's own writes always have both, and would not have noticed a design that still needs both), and the
version.

Checks:

- `make lint`: no warning. `make sim`: passes. No proof reads the changed files. The whole suite from fresh: 291 passed, none failed. (The tree before has 365,
  counted and not run: the model's tests run once in each format, so 73 fewer there, and one run of the bench less.)
- Ten deliberate faults in `rast_regs.sv`, each in a copy, against four tests of the bench in the `indexed` format, each
  caught by at least one: bit 12 needed too; bit 12 enough
  by itself; bit 12 read back; version 1; place 6 after word 5; the colours' place after the depths without shading; a
  rejected triangle that goes on to attribute setup; no attribute setup for a list; bit 11 not cleared by a reset; the
  old list's last word.

## Not done

Synthesis, placement and the board. The triangle LOD worked out in the FPGA (GEO-18) is to join
version 2 later.
