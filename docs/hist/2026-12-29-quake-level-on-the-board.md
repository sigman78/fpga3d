# The level on the board, live

*2026-12-29 · step 2 of the demo to walk through (step 1: `2026-12-29-quake-level-on-the-model.md`) · `sw/host/walk.py`, `gl.py`, over the
FT232H link*

    python sw/host/walk.py PAK --link ft245              # fly
    python sw/host/walk.py PAK --link ft245 --bench 60   # measure
    python sw/host/walk.py PAK --link ft245 --compare    # against the model

At the place where the player starts, the board's picture is the model's in every pixel. The level is in its memory after 0.3 s.

## How fast

60 places, 3 frames at each, turning by a degree; ms, with the filter "auto":

| | median | 95% | most |
| --- | --- | --- | --- |
| PC: choose, transform, clip | 1.6 | 2.1 | 2.5 |
| rasteriser busy | 7.2 | 13.3 | 16.5 |
| whole frame, with waiting for the screen | 17.0 | 21.0 | 34.0 |
| triangles | 371 | 1,019 | 1,523 |

(The PC's row adds up the two parts' own numbers.) On average 58 frames a second; 92% of the frames are done within one refresh. The estimate of step 1 was too high this time: 9.7, 16.3
and 18.3 ms for the rasteriser.

**At the start it was 30 frames a second**, though the rasteriser was busy for only 12.1 ms: the frame took 18.8, a little more than a refresh, and then waited for the
second one. What was done:

- The picture and the depth are cleared while the PC works the frame out: 18.0 ms. (At first the colour was not cleared at all, as the level covers every
  pixel. That gained nothing measurable, and see below.)
- A third picture in the memory. A frame that takes longer than a refresh does not wait for the screen; one that is quicker does, for the least lag. **56 frames a second.**

## The link and the drawing do not overlap

2.0 ms on the PC, 12.1 ms of drawing, and 46 kB at 12.9 MB/s, 3.6 ms, are 17.7 of those 18.0. It fits what `gpu-spec.md` says at CMD-02: a write to
the rasteriser waits while it draws, and only 2 kB fit in front of it. (Worked out from the sum, not measured in the FPGA.) A larger FIFO or commands in the SDRAM (CMD-07) could win about 3 ms a frame here, more
than any of the filters.

## Trilinear filtering only where it matters

The user's wish. The rule: trilinear filtering hides the line where one mip level gives way to the next, so a surface needs it if it has such a line, that is, if its LOD crosses a half somewhere on it.
All parts of one flat surface with one texture count together (the level's compiler cuts large ones up), or there would be a seam. Checked on the model in 16 views: of a million pixels drawn with
bilinear filtering 44 were across a line, 6 at most in one surface.

It wins less than hoped: the rasteriser's median is 7.5 ms with trilinear filtering everywhere, 7.2 with the rule, and 6.1 with none. About half of the pixels are on surfaces with a line.

## Hidden walls

The level brings a table of what can be seen from where, and it is used. What is left is walls inside the visible part that hide each other: 2.2 screens of pixels are drawn for one that is seen. The tree of the level (BSP) could give the order from near to far, but
the FPGA tests the depth after it has fetched the texture, so the order saves nothing today. The areas behind closed doors, which Quake 2 leaves out too, are 3% of what the table lets through in
this level: not done.

## The missing sky, found by the user

Flying, the user saw the outside vanish behind some windows, at some angles. 86 of the level's 214 sky faces are marked both as sky and as not to be drawn, and `bsp.py` let the second mark win.
Where only those were in view no sky was drawn, and with the colour not cleared an old picture stayed there. Of 900 random views that a standing player can have, 122 had rays that met no
face at all; now 7, all of them from less than 2 units from a wall.

**Why the checks of step 1 missed it:** the rays were compared with the faces as the loader gave them, without the hidden ones, and a ray that met nothing was not counted as a fault. In a closed
level that is the plainest fault there is. The test level's sky now has both marks.

Still different: a sky face does not hide what is behind it. In 13 of the 900 views something shows that should be sky, up to a third of the picture in the worst.

## Not tested

The mouse and the window on a real display: the loop was run on the board with a window that nobody sees and keys from a program. Lag from key to light: step 3.
