# Terminology pass: the standard names for things

*2026-12-20 · names only: no change to what the design does · the bitstream on the board is
the one from before*

## What set it off

The user, looking at stage 4: "why you call vertices as corners? its very non standard. what
is 256 "corners" memory? is that vertex cache or vertex buffer?" And then: "i want to do
terminology alignment pass on source code/docs - use proper domain dictionary."

The words were mine. The project's documents are written in plain English, and I had carried
that rule from the sentences into the nouns: "corner" for vertex, "kept corners" for the
vertex buffer, a corner's "number" for an index, "values at the corners" for vertex
attributes, "steps" for gradients, "set-up" for triangle setup, "smaller copies" for mip
levels, "left out by the way they go round" for back-face culling by winding. Each is
understandable. Together they made a private vocabulary that a reader who knows graphics
hardware has to translate back, and that nobody can search for.

The rule now: a thing that has a term of art is called by it; plain English is for the
sentences around the terms. `docs/glossary.md` has the terms and every renamed name.

## What changed

Names only. No register address, no bit, no word layout, no arithmetic.

- **Registers**: `RAST_VTX_ADDR`, `RAST_VTX_DATA`, `RAST_PRIM`, `RAST_INDEX` (were
  `RAST_CORNER_AT`, `RAST_CORNER`, `RAST_KIND`, `RAST_DRAW`); mode bits `MODE_EDGE_SETUP` and
  `MODE_ATTR_SETUP` (were `MODE_CORNERS`, `MODE_VALUES`).
- **Modules**: `rast_edge_setup`, `rast_attr_setup`, `rast_prim_assembly` (were `rast_setup`,
  `rast_values`, `rast_gather`), with their test benches and tests. They now sit beside
  `rast_edge` and `rast_attr`, the inner loop's blocks that they prepare.
- **Library**: `load_vertices`, `draw_indexed(indices, topology, cull)`, `alloc_vertices`,
  `near_plane`, `edge_setup`, `attr_setup`; the four submission formats are `gradients`,
  `positions`, `vertices`, `indexed` (were the "ways" `edges`, `corners`, `values`, `kept`);
  `--format` on the command line.
- **Model and signals**: see the glossary's tables.
- **Documents**: `docs/edge-setup.md`, `docs/attribute-setup.md`, `docs/vertex-buffer.md`
  (were `edges-in-fpga.md`, `values-in-fpga.md`, `corners-kept.md`), and the prose of every
  document, comment and docstring that used the old words, the history entries included.
- **Not changed**: `docs/worklog.md`, which is append-only, and the file names under
  `docs/hist/`, which the worklog refers to. An entry called `...-corners-kept-wired-in.md`
  now has the title "Vertex buffer and indexed drawing, wired in".
- **New**: `docs/glossary.md`, and `docs/command-stream.md`, which the user asked for in the
  same breath ("do we have anywhere good brief description of gpu command design?"). There was
  none: the wire format was in one header, the register map in another, the formats in three
  design documents.

72 files, about 4,400 lines changed.

## How it was done

1. **Identifiers, by script.** Names that mean one thing everywhere (registers, constants,
   modules, files) by whole-word replacement over all tracked files. Names that mean several
   things (`corners`, `values`, `kind`, `way`, `keep`, `draw`) by Python's tokenizer, which
   tells a name from a comment and an attribute from a local, with a table per file; in
   SystemVerilog by the text before `//` only.
2. **Prose, by readers.** No pattern turns "the numbers before it are forgotten" into "the
   indices before it are dropped". Nine agents each read a group of files from top to bottom
   with the glossary as their brief, and changed comments, docstrings and documents only.
3. **A check that the prose pass changed no code.** A snapshot of the sources before it, and a
   comparison after: Python by syntax tree with docstrings blanked, SystemVerilog by the text
   before `//`. 26 source files changed, none in its code.
4. Then the names the readers reported as still old, by script again, and the whole check.

## What went wrong on the way

- **Whole-word replacement over all files reaches too far.** `u_values` was also the delay
  line's RAM, `KINDS` a table in the timing script, `nothing_to_draw` a test of the 2D unit,
  `Kept` a word at the start of a sentence in a history entry ("(Vertex anyway.)"). Found by
  reading the diff of files that had no business changing, and by the readers.
- **A rename by token does not know scope.** `self.keep` of a class in the precision study
  became `self.load_vertices`; a local `kind` that chose a random action became `topology`.
  Both ran correctly and read wrongly. A reader found each.
- **Definitions and their uses renamed by different rules.** The rule "after a dot" renamed
  calls of a method and not its `def`; the rule for keyword arguments renamed a parameter's
  uses in calls and not in the body. The model's tests stopped five times on such a half
  rename before all 215 passed.
- **`--edges` stopped working without an error.** The option stored to `dest="way"`; the
  program had come to read `args.format`. Nothing fails: the option is accepted and ignored.
  A reader of the documents noticed it. It is `--gradients` now.

## Found on the way, not changed

The readers were asked to report what looks stale or wrong and to leave it. None of it is
terminology:

- `docs/design.md` "The rasteriser" and `docs/diagrams/raster.mmd` describe the `gradients`
  format only: no setup stages, no vertex buffer. `design.md` still says the PC does
  everything that needs a division; `rasteriser.sv`, `rast_edge.sv` and the library's module
  docstring say the same.
- `raster.mmd` says "9 x rast_attr"; the engine has seven. `system.mmd` says the texture is in
  block RAM; it is in the SDRAM behind a cache. `memory.mmd` gives the input FIFO as 1,024
  bytes; the board's is 4,096.
- `design.md` gives a texture fetch as about 78 clocks; measured on the board it is 87 to 89.
- `rast_attr.sv`'s header lists depth and colours as its users; S, T and Q use it too.
- The headers of the two setup test benches say what the register block "will" do.
- `docs/attribute-setup.md`'s status note opens with "steps 1 to 3 of 4" and ends with step 4
  done.
- The demo's docstring gives bytes a triangle for the `gradients` format, which is no longer
  what the demo sends by default.
- `test_rasteriser.py` says "the first 76,800" pixels of a depth buffer that this bench makes
  3,000 words long.

## Left as it is

- `Vertex.w`, `V_W`, `ws=`: the library takes w, the distance; the vertex buffer holds 1/w,
  scaled. The documents say which is meant; the names still say "w" for both.
- `rast_attr_setup` has an enumeration `V_Z, V_B, ...` of attributes, and `rast_prim_assembly`
  has `V_X, V_Y, ...` for a vertex's words. Same prefix, two meanings, never in one file.
- Local names in tests (`way`, `kept`, `nothing`), where they are a loop's own.
- `promise`, this project's module for an assumption that simulation checks. It is not a
  graphics term and has no standard name that fits better.

## What it showed about the design

Writing `docs/command-stream.md` with the standard words made the vertex buffer's rough edges
easy to see, because each has a name in other designs: the vertex format is implied by the
mode register and not stated; the index stream carries a LOD word per triangle when mip
levels are on; drawing is a side effect of the index that completes a triangle; 256 vertices
is a batch, not a mesh. The document lists them and three directions. None is decided.

## Checks

`make check FRESH=1` on the renamed tree: lint of 48 modules, 259 tests, 14 proof files, the
video simulation, all pass. Three strings in tests were reworded after that run, and those
three test files run again.

Not placed and routed again. The logic is the same, but the place-and-route tool's result
depends on names too, so the next build should count its seeds anew (the rule: 7 of 8 at
83.33 MHz). The board still holds the bitstream from before the pass; the library's register
addresses are unchanged, so it works with it as it is.
