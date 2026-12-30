# Triangles that draw nothing: who takes them out?

*2026-12-30. The user asked where dropping culled triangles earlier in the FPGA (SPD-12) would be a win at all, as the PC prepares all geometry. Measured, nothing built. Decided by the user: postponed, since it is open whether the PC or the FPGA should do it, or each a part.*

**SPD-12 wins nothing today.** The library culls on the PC, before it packs and sends, and has the FPGA's culling turned off. No triangle of any workload is left for it. The PC's culling takes 0.1 to 0.6 ms a frame, and a triangle that is not sent also costs no time on the link. The FPGA's culling is used by the solids of the `raster.py` demo. It would matter if meshes stayed in the board's memory and were transformed there (GEO-21, decided against).

**But many triangles that are sent draw nothing.** They face the viewer and lie between the pixels' centres. The mean of a frame, counted with the reference model's own edge setup:

| | terrain | knot | boxes | quake, 24 frames | quake, the heaviest |
| --- | --- | --- | --- | --- | --- |
| Triangles sent | 2,351 | 5,488 | 2,145 | 1,069 | 4,882 |
| rejected early in edge setup: no row, or no area | 101 | 92 | 57 | 134 | 1,230 |
| set up in full, and then no pixel | 203 | 405 | 63 | 207 | 1,169 |
| together | 13% | 9% | 6% | 32% | 49% |

## What it gives on the PC

Tried in a scratch copy of the library: after culling, a face goes too if the box around it, in the sixteenths of a pixel that are sent, holds no pixel's centre. Four lines. Frames on the RTL, in ms:

| | terrain | shuffled | knot | boxes | quake, 24 frames | quake, the heaviest |
| --- | --- | --- | --- | --- | --- | --- |
| as it is | 8.47 | 13.02 | 14.44 | 9.11 | 7.89 | 20.56 |
| without those faces | 8.28 | 12.50 | 14.26 | 9.05 | 7.50 | 16.89 |
| triangles sent | 2,255 | 2,255 | 5,395 | 2,124 | 902 | 3,248 |
| the PC prepares: before, after | 4.8, 5.1 | 11.9, 11.8 | 2.8, 3.6 | 6.1, 6.4 | 2.9, 2.7 | 7.8, 6.4 |

- **General meshes gain 1 to 4%,** and the PC takes up to 0.8 ms more for them. The heaviest Quake view gains 18%.
- **The box does not find all.** A thin triangle can pass between centres that its box holds: in the knot 93 of 497 are found, in the heaviest view 1,634 of 2,399.
- **The pictures:** every frame draws the same number of pixels. The workloads are the same in every pixel. Of the 24 Quake frames 6 differ, in 1 to 105 pixels (the heaviest view only in the order of drawing): the library chooses the mip filter for all polygons of a surface together, and one that is gone has no say in it. If this is built, that choice should be made before they go, and then the pictures should be the same.

## What the FPGA could do

It finds all of them, exactly, but late: the triangle has crossed the link and been assembled by then. Those without a row or an area already leave early in edge setup. Those with rows and no pixel pay for all of setup. The box's other half, "no column's centre", would be a few comparisons more at the place where the rows are looked at. The exact answer needs edge setup's divisions, and those are most of what it takes.

So a split is possible: the PC drops what its box shows, which saves the link and everything after it, and the FPGA drops early what still comes. Not decided.

## Also decided

The library goes on rounding 1/w to 20 bits (`2026-12-30-one-triangle-format.md`). The user sees no difference.
