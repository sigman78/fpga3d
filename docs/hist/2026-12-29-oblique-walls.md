# Oblique walls: blurred, and a seam at the corner

*2026-12-29 · asked by the user, who saw it in the Quake 2 level · changed on the PC only: `gpu.py`, `gpu_pass.py`, `walk.py`*

## Why

A wall seen obliquely is squeezed in one direction: a pixel covers four texels along it and one from top to bottom, say. The FPGA takes one mip level for both directions, from the larger of the two numbers (`triangle-lod.md`),
as all hardware without an anisotropic filter does. So the direction that is not squeezed is blurred as well. The wall that faces the eye next to it is not squeezed, and is drawn from a sharper level of the same texture: that is the seam.

## What was done

A surface gets an LOD bias (TEX-20, the register was there) for how much it is squeezed: 0.6 of the mip levels between its longer and its shorter direction, in half levels, at most 2. `Sampler(anisotropy=4)` asks for it; `walk.py` does.

- The squeeze is the ratio of the two axes of the ellipse that a pixel covers on the texture, so it does not matter how the texture lies on the wall.
- One bias for a whole surface, the mean over its parts by their size. One for each polygon would make seams inside a wall.
- "auto" (trilinear only where a line between two levels would show) looks at the levels *with* the bias.
- A surface that is enlarged all over gets none: it is drawn from the largest level anyway.
- Within a draw call, surfaces with the same bias are drawn together.

## Compared with the ideal

Four corners of the level on the board, against a picture of 36 samples a pixel; trilinear everywhere, no dither. Error: root of the mean square, 1 is black to white. Detail: 100% is the ideal's.
Shimmer: the error of the change from one picture to the next, a step further on.

| View | Error before | after | Detail before | after | Shimmer before | after |
| --- | --- | --- | --- | --- | --- | --- |
| 0, corridor with slats | 0.0174 | 0.0122 | 98% | 118% | 0.0125 | 0.0125 |
| 1 | 0.0149 | 0.0139 | 103% | 120% | 0.0166 | 0.0162 |
| 2, corridor | 0.0177 | 0.0139 | 92% | 114% | 0.0132 | 0.0128 |
| 3 | 0.0145 | 0.0135 | 105% | 122% | 0.0170 | 0.0166 |

0.75 instead of 0.6 is no nearer to the ideal but for view 2 (0.0131), and shimmers more than before. 0.5 is a little further off. A bias of -1 for everything, tried first, makes facing walls too sharp (detail up to 145%).
Copies of the textures squeezed in one direction were tried too: better than nothing, worse than this, and one view shimmered by a fifth more.

It costs 0.8 ms a frame, in the mean of 60 views: about 30 more changes of a register at 0.03 ms each on the PC, and 250 more texture blocks fetched (0.2 ms).

## What is left

A very oblique wall is still softer than the ideal, and a little sharper than it should be along its length. The real thing is two or more samples along the longer direction (TEX-22), more texture visits for those pixels; that is for after the early depth test.

## Checks

The squeeze against its cosine for walls at known angles; the bias in the register; parts of a surface get the same; the order of drawing changes no pixel; "auto" against "linear" and "nearest" where the bias decides. 15 deliberate faults, here and in the sky's rectangle:
10 were caught at first, all after the tests were tightened.
