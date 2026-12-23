# Colour and alpha in perspective: model and library

*2026-12-22. ATT-07. The design: `../perspective-colour.md`. No hardware changed.*

A vertex's colour can now follow the perspective as the texture does: `r.perspective_color()`. It is a quality setting, off at first.

![Left linear, middle in perspective, right 1,152 small triangles](2026-12-22-colour-in-perspective-model.png)

Top: two textures mixed by the vertices' alpha. Bottom: colours alone, without texture. Left and middle are two triangles each. Against the floor of small triangles,
in a strip down the middle, linear colour is 38 (top) and 71 (bottom) of 255 off on average; in perspective 3.7 and 2.0, with dithering and 16-bit colour in both.

## Choices

**With the bit off nothing changes, to the bit.** The hardware will have one way for both kinds of colour, but the stop at 0 and 255 belongs to the new one only. A linear colour takes
bits 23 to 16 of its interpolant, also where a list's words lead outside 0 to 255.

**It is a fact of the triangle, not of the mode.** Triangle setup serves lists on `RAST_PARAM` too, and their colours have other words. So the model notes for each triangle whether its
colour is in perspective, as it does for alpha.

**The library asks the design first.** Without texture a vertex gets two words more, 1/w. A design without the feature ends the vertex before them, and would take them for the next
vertex's x and y. So on such a design `perspective_color()` returns False and colour stays linear.

**Distances without texture coordinates are still dropped while it is off.** So a program that gave them all along sends what it sent. Vertices loaded while it was off have no
distance and stay linear: set it before loading.

## Checked

- 14 new test runs (7 tests). Colour as drawn, and alpha through the alpha test, within one step of a fraction worked out apart from the model, with vertices up to 4,000 times as far;
  a floor cut along either diagonal has the same colours; three vertices of one colour give the picture of linear colour, in random states.
- 23 deliberate faults. The first run noticed 21. The two others were gaps in the tests: a quotient far below 0, and what is sent for an unindexed triangle with distances. Closed.
- `check` of the library, model against model: 204 triangles in perspective, 102 of them without texture.
- The FPGA's design as it is, against the model made without it (`perspective_color=False`): 213 of 213 rasteriser jobs, and the 15 other tests that read a changed file.

## For a write-up

- The first version of the seam test failed, and the test was wrong: the floor narrowed to a fifth, and its far side was given six times the distance. No perspective draws that floor,
  and the two ways to cut it then differ. The test had found an impossible scene.
