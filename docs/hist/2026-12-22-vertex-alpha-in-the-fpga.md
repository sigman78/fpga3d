# Vertex alpha in the FPGA

*2026-12-22. ATT-06, BLD-09, DEF-12. The design: `../vertex-alpha.md`; how it was decided: `2026-12-22-vertex-alpha-design-and-model.md`.*

Nothing in it surprised: one attribute more in attribute setup, one interpolator, one product. What is worth keeping is around it.

## Choices

**Read order.** Red's results are written over the words that the colours came in. So whoever reads those words has to be done before: blue,
green, alpha, then red. Alpha's own results go beyond the end of any list, where they are in nobody's way.

**255, not a switch.** Without vertex alpha the pixel carries 255, and 255 times anything is that thing, exactly. So the product is always taken, and
there is no choice behind it: a choice in the same clock as a product was this design's slowest path twice.

**A question asked once a triangle.** "Has this triangle an alpha at its vertices?" depends on four things: the mode bit, shading, the format, and whether it
came by indices. It is answered once, as the triangle starts. The engine sees one flip-flop.

## A fault found by reading (DEF-12)

The fourth of those things had been forgotten once. The second texture's triangle LOD was set to level 0 when mode bit 11, triangle setup, was
off. But an indexed triangle goes through triangle setup whatever that bit says, and the number made for it was thrown away. The model had it right. No
test drew an indexed triangle with two textures while the program's own format was `pc_setup`, so the two were never compared there. The test that does fails
on the design before.

## Checked

- 203 rasteriser cases in five builds. Attribute setup alone with up to ten
  attributes, and the whole core.
- 12 deliberate faults in the RTL, all noticed. Among them each side of "which triangles have it", and the alpha taken a stage early and a stage late.
- On the board: random pictures in all three formats, the light map corridor, DEF-12's case, and the picture below, every pixel the model's.

![Vertex alpha on the board](2026-12-22-vertex-alpha-smoke.png)

## For a write-up

- A factor of 1 is cheaper than a multiplexer.
- Two features that depend on the same condition: write the condition down once, and give it a name.
